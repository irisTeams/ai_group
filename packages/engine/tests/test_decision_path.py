"""Independent-chat RAG, scoped history, model selection and local hot paths."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import math
import os
import ssl
import struct
import unittest
from unittest.mock import patch
from uuid import uuid4

from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy import select

from app.core.http_client import client_options
from app.models.document_index import DocumentIndex
from app.models.memory import ProjectSession
from app.models.orm import Chunk, KnowledgeBase, ModelConfig, Session, SessionMessage
from app.models.research import EvidenceItem, ResearchRun
from app.services.documents.retrieval import rank_retrieval_inputs, vector_matches
from app.services.documents.text_search import candidate_terms, terms, rank_texts
from app.repositories.research import session_research
from app.services.discussion.evidence_allocation import fit_evidence
from app.services.web_search.research import IndependentResearch, ResearchContext
from app.services.projects.context import build_context_snapshot, persist_context_evidence, shared_context_sources
from tests import test_documents as fixtures


class DecisionPathTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.DocumentIntegrationTests.asyncSetUp
    asyncTearDown = fixtures.DocumentIntegrationTests.asyncTearDown
    upload = fixtures.DocumentIntegrationTests.upload

    async def independent(self):
        async with self.factory() as db:
            (await db.get(ProjectSession, "session")).project_id = None
            db.add(ModelConfig(id="peer", name="Second", model_name="mock", provider_id="provider",
                               api_key="fake", context_window=32768))
            await db.commit()
        self.inputs = []
        inputs = self.inputs

        class Capture(ReplayChatCompletionClient):
            def __init__(self, model):
                super().__init__(["Decision provided"] * 20)
                self.model_id = model.id

            async def create_stream(self, messages, **kwargs):
                inputs.append((self.model_id, str(messages)))
                async for event in super().create_stream(messages, **kwargs):
                    yield event

        for module in ("app.routers.single_chat", "app.services.discussion.debate_service"):
            self.enterContext(patch(module + ".create_model_client", side_effect=Capture))

    async def test_independent_chat_shares_one_retrieval_with_all_models_and_selected_chief(self):
        await self.independent()
        await self.upload()
        await self.upload(name="duplicate.txt")
        await self.upload("comet budget is 999999", name="other.txt", kb="kb-b")
        body = {"session_id": "session", "model_ids": ["model", "peer"], "chief_judge_id": "peer",
                "request_id": str(uuid4()), "task_intent": "decision", "question": "comet budget",
                "knowledge_base_ids": ["kb-a"], "max_response_models": 0}
        with patch("app.services.documents.retrieval.rank_texts", wraps=rank_texts) as ranking:
            result = await self.client.post("/api/discussion/start", json=body)
            self.assertEqual(result.status_code, 202, result.text)
            self.assertEqual(ranking.call_count, 1)
        self.assertEqual(len(self.inputs), 5)
        self.assertEqual(self.inputs[-1][0], "peer")
        for _, prompt in self.inputs:
            self.assertIn("4173", prompt)
            self.assertIn("决策建议", prompt)
            self.assertNotIn("budget is 999999", prompt)
        async with self.factory() as db:
            run = await db.get(ResearchRun, result.json()["run_id"])
            self.assertEqual(run.options["configuration"]["chief_id"], "peer")
            self.assertEqual(len(run.context_snapshot["documents"]), 1)
            self.assertEqual(len((await db.scalars(select(EvidenceItem))).all()), 1)
        retry = await self.client.post("/api/discussion/start", json=body)
        self.assertEqual(retry.json()["run_id"], result.json()["run_id"])
        for change in ({"knowledge_base_ids": []}, {"chief_judge_id": "model"}):
            conflict = await self.client.post("/api/discussion/start", json={**body, **change})
            self.assertEqual(conflict.status_code, 409)
        self.assertEqual(len(self.inputs), 5)

    async def test_web_failure_never_denies_an_available_document_in_single_chat(self):
        await self.independent()
        await self.upload()
        with patch.object(IndependentResearch, "collect", return_value=ResearchContext()) as search:
            result = await self.client.post("/api/chat/send", json={
                "session_id": "session", "model_id": "model", "knowledge_base_ids": ["kb-a"],
                "web_search": True, "message": "comet budget", "task_intent": "research"})
        self.assertEqual(result.status_code, 202, result.text)
        search.assert_awaited_once()
        self.assertEqual(len(self.inputs), 1)
        prompt = self.inputs[0][1]
        self.assertIn("4173", prompt)
        self.assertIn("没有可用的网页证据", prompt)
        self.assertNotIn("本次没有可用的外部证据", prompt)
        self.assertIn("资料调研", prompt)
        self.assertIn(search.await_args.kwargs["run_date"].isoformat(), prompt)

    async def test_single_resend_preserves_scope_and_withdrawal_blocks_indirect_recall(self):
        await self.independent()
        doc_id = await self.upload()
        result = await self.client.post("/api/chat/send", json={"session_id": "session", "model_id": "model",
            "message": "comet budget", "knowledge_base_ids": ["kb-a"]})
        self.assertEqual(result.status_code, 202, result.text)
        self.assertIn("4173", self.inputs[-1][1])
        path = "/api/sessions/session/messages/" + result.json()["user_msg"]["id"] + "/resend"
        edited = await self.client.post(path, json={"content": "check comet budget", "request_id": str(uuid4())})
        self.assertEqual(edited.status_code, 202, edited.text)
        self.assertIn("4173", self.inputs[-1][1])
        async with self.factory() as db:
            async def snapshot(ids):
                return await build_context_snapshot(db, "session", "comet budget", {"knowledge_base_ids": ids})
            self.assertEqual((await snapshot(["kb-a"]))["excluded_history_rounds"], [])
            prior = {"session_id": "session", "round": edited.json()["round"]}
            self.assertIn(prior, (await snapshot([]))["excluded_history_rounds"])
            (await db.get(DocumentIndex, doc_id)).version += 1
            await db.commit()
            self.assertIn(prior, (await snapshot(["kb-a"]))["excluded_history_rounds"])
        follow = await self.client.post("/api/chat/send", json={"session_id": "session", "model_id": "model",
            "message": "continue", "knowledge_base_ids": []})
        self.assertEqual(follow.status_code, 202)
        self.assertNotIn("4173 yuan", self.inputs[-1][1])
        self.assertNotIn("Decision provided", self.inputs[-1][1])

    async def test_ranked_references_survive_hashed_source_ids_and_a_small_model_window(self):
        snapshot = {
            "memory_enabled": True,
            "documents": [{"chunk_id": str(i), "index_version": 1, "docnm_kwd": f"Doc {i}",
                           "content_with_weight": f"Rank {i} " + "long " * 890} for i in range(1, 9)],
            "history": [{"message_id": f"message-{i}", "round": i, "content": f"Past {i}"} for i in range(1, 7)],
        }
        async with self.factory() as db:
            for number in range(1, 4):
                run = ResearchRun(id=f"run-{number}", session_id="session", round=number,
                                  question="Which plan?", context_snapshot=snapshot)
                db.add(run)
                await db.flush()
                await persist_context_evidence(db, run)
                shared = await shared_context_sources(db, run.id)
                documents = [s for s in shared if s["kind"] == "document"]
                subset, _ = fit_evidence(documents, 360)
                self.assertTrue(0 < len(subset) < len(documents))
                self.assertEqual(subset[0]["title"], "Doc 1")
                saved = (await session_research(db, "session"))["sources"]
                for sources in [shared, [s for s in saved if s["run_id"] == run.id]]:
                    self.assertEqual([s["title"] for s in sources if s["kind"] == "document"],
                                     [f"Doc {i}" for i in range(1, 9)])
                    self.assertEqual([s["excerpt"] for s in sources if s["kind"] == "history"],
                                     [f"Past {i}" for i in range(1, 7)])

    async def test_invalid_selections_are_rejected_before_acceptance(self):
        async with self.factory() as db:
            (await db.get(KnowledgeBase, "kb-a")).enabled = False
            await db.commit()
        body = {"session_id": "session", "model_ids": ["model"], "question": "comet budget"}
        for change in ({"knowledge_base_ids": ["kb-b"]}, {"knowledge_base_ids": ["kb-a"]},
                       {"chief_judge_id": "absent"}):
            result = await self.client.post("/api/discussion/start", json={**body, **change})
            self.assertEqual(result.status_code, 400, result.text)
        async with self.factory() as db:
            self.assertIsNone(await db.scalar(select(ResearchRun)))
            self.assertIsNone(await db.scalar(select(SessionMessage)))

    async def test_long_question_keeps_trailing_lookup_terms(self):
        await self.independent()
        await self.upload()
        intro = " ".join(f"background{i}" for i in range(55))
        question = intro + " 请对比前文的需求，最终选择应符合哪个方案？具体要核实的是 comet budget"
        seen = candidate_terms(question)
        self.assertEqual(len(set(seen)), 24)
        self.assertEqual(seen[-2:], ["comet", "budget"])
        result = await self.client.post("/api/chat/send", json={
            "session_id": "session", "model_id": "model", "message": question,
            "knowledge_base_ids": ["kb-a"]})
        self.assertEqual(result.status_code, 202, result.text)
        self.assertIn("4173", self.inputs[-1][1])

    async def test_revoked_chunk_during_ranking_removes_historical_answer_and_citation(self):
        await self.independent()
        doc_id = await self.upload()
        async with self.factory() as db:
            link = await db.get(ProjectSession, "session")
            link.project_id = "project-a"
            link.use_memory = True
            db.add(Session(id="next", model_ids=["model"]))
            await db.flush()
            db.add(ProjectSession(session_id="next", project_id="project-a", use_memory=True, recall_history=True))
            await db.commit()
        body = {"session_id": "session", "model_id": "model", "message": "comet budget and terms"}
        first = await self.client.post("/api/chat/send", json=body)
        self.assertEqual(first.status_code, 202, first.text)
        async with self.factory() as db:
            initial = await build_context_snapshot(db, "next", "comet budget", {})
            self.assertEqual([item["session_id"] for item in initial["history"]], ["session"])

        async def withdraw(*args, **kwargs):
            async with self.factory() as db:
                chunk = await db.scalar(select(Chunk).where(Chunk.doc_id == doc_id))
                chunk.available_int = False
                await db.commit()
            return await rank_retrieval_inputs(*args, **kwargs)

        with patch("app.services.projects.documents.rank_retrieval_inputs", side_effect=withdraw):
            second = await self.client.post("/api/chat/send", json={**body, "session_id": "next",
                                                                    "message": "comet budget"})
            self.assertEqual(second.status_code, 202, second.text)
        async with self.factory() as db:
            run = await db.get(ResearchRun, second.json()["run_id"])
            self.assertEqual(run.status, "done", run.error)
            self.assertFalse(run.context_snapshot["history"])
            self.assertFalse(run.context_snapshot["documents"])
            self.assertIn({"session_id": "session", "round": 1}, run.context_snapshot["excluded_history_rounds"])
            self.assertIsNone(await db.scalar(select(EvidenceItem).where(
                EvidenceItem.run_id == run.id, EvidenceItem.kind.in_(["history", "document"]))))
        self.assertNotIn("4173 yuan", self.inputs[-1][1])
        self.assertNotIn("comet budget and terms", self.inputs[-1][1])

    async def test_history_window_pages_whole_visible_rounds_with_matching_evidence(self):
        async with self.factory() as db:
            for number in range(1, 46):
                run_id = f"receipt-{number}"
                superseded = number in {7, 27}
                db.add(ResearchRun(session_id="session", id=run_id, round=number, question="test", status="done",
                                   options={"superseded": superseded}))
                for role in ("user", "ai"):
                    db.add(SessionMessage(session_id="session", type=role, round=number, content=str(number),
                                          metadata_={"run_id": run_id, "superseded": superseded}))
            await db.flush()
            db.add_all(EvidenceItem(run_id=f"receipt-{number}", model_id="model", title="source",
                                    excerpt="synthetic evidence", content_hash="stub") for number in range(1, 46))
            await db.commit()
        url = "/api/sessions/session"
        seen = set()
        before = None
        for remaining, size in ((23, 20), (3, 20), (0, 3)):
            query = {"round_limit": 20}
            if before:
                query["before_round"] = before
            response = await self.client.get(url, params=query)
            self.assertEqual(response.status_code, 200)
            body = response.json()
            timeline = body["timeline"]
            self.assertEqual(timeline["remaining"], remaining)
            self.assertEqual(len(body["messages"]), size * 2)
            rounds = {item["round"] for item in body["messages"]}
            self.assertEqual(len(rounds), size)
            self.assertFalse(rounds & seen)
            self.assertEqual({run["round"] for run in timeline["research"]["runs"]}, rounds)
            self.assertEqual({item["run_id"] for item in timeline["research"]["sources"]},
                             {f"receipt-{number}" for number in rounds})
            seen |= rounds
            before = min(rounds)
        self.assertEqual(seen, set(range(1, 46)) - {7, 27})
        full = (await self.client.get(url)).json()
        self.assertNotIn("timeline", full)
        self.assertEqual(len(full["messages"]), 86)
        self.assertEqual((await self.client.get(url + "?round_limit=501")).status_code, 422)
        self.assertEqual((await self.client.get(url + "?before_round=2")).status_code, 400)


@unittest.skipUnless(os.environ.get("RUN_MYSQL_CONCURRENCY") == "1", "Opt in to isolated MySQL schema tests")
class MySQLDecisionPathTests(DecisionPathTests):
    mysql = True


class LocalPerformanceContracts(unittest.TestCase):
    def test_sparse_bm25_matches_full_counts_including_overlaps(self):
        texts = ["哈哈哈哈，上海的年度预算为4200元。", "甲、上海。A1_B2方案", "哈？哈！", "no match", "",
                 "甲乙丙丁" * 300, "".join(chr(0x4e00 + i) for i in range(60))]
        for question in ("哈哈哈", "哈", "上海年度预算 4200", "A1_b2 甲", texts[-1], ""):
            docs = [Counter(terms(text)) for text in texts]
            average = sum(sum(doc.values()) for doc in docs) / len(docs)
            expected = {}
            for index, doc in enumerate(docs):
                for term in set(terms(question)) & doc.keys():
                    df = sum(term in other for other in docs)
                    weight = math.log(1 + (len(docs) - df + .5) / (df + .5))
                    expected[index] = expected.get(index, 0) + weight * doc[term] * 2.2 / (
                        doc[term] + 1.2 * (.25 + .75 * sum(doc.values()) / average))
            result = dict(rank_texts(question, texts))
            self.assertEqual(result.keys(), expected.keys())
            for index in expected:
                self.assertAlmostEqual(expected[index], result[index])

    def test_vector_batches_reject_invalid_rows_and_preserve_indices(self):
        data = [(i, struct.pack("<2f", 0, 1)) for i in range(135)]
        data.extend([(200, b"bad"), (201, struct.pack("<2f", 0, 0)), (202, struct.pack("<2f", math.inf, 0)),
                     (203, struct.pack("<2f", 3, 4)), (204, struct.pack("<2f", 1, 0))])
        self.assertEqual(vector_matches(data, [1, 0], .2), {203: .6, 204: 1.0})

    def test_http_client_reuses_verified_roots_without_sharing_credentials(self):
        with ThreadPoolExecutor(4) as pool:
            contexts = list(pool.map(lambda _: client_options()["verify"], range(8)))
        self.assertTrue(all(value is contexts[0] for value in contexts))
        self.assertEqual(contexts[0].verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(contexts[0].check_hostname)
        self.assertEqual(set(client_options()), {"verify"})
