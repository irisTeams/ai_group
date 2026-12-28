"""Acceptance tests for decision data flow, not a score for any real provider.

Submit real FastAPI requests and use the production agents, retrieval, budget,
review scheduler and durable timeline. Only external providers are simulated.
The course simulator can read only the prompt delivered to the current seat.
Expected choices are specified separately in the tests.
"""
from dataclasses import dataclass
import json
import re
import unittest
from unittest.mock import patch
from uuid import uuid4

from autogen_core.models import CreateResult, RequestUsage
from autogen_ext.models.replay import ReplayChatCompletionClient
import httpx
from sqlalchemy import select

from app.models.orm import Chunk, Document, KnowledgeBase, ModelConfig
from app.models.research import RunEvent
from app.models.web_search import WebResult
from app.services.discussion.finalization import RunFinalizer
from app.services.discussion.stream_hub import StreamHub
from app.services.web_search.research import IndependentResearch
from tests import test_memory as fixtures


SEATS = ("model", "planner", "auditor")
QUERY = "按费用与交付期限比较三门课程。在所有可行课程中选择评分最高的，费用冲突按较高值预留。"
CATALOGUE = (
    "北辰课程 学费 4300 材料费 450 交付 2032-06-18 评分 98",
    "青岚课程 学费 3800 材料费 280 交付 2032-05-30 评分 90",
    "白鹭课程 学费 3100 材料费 100 交付 2032-05-20 评分 82",
)
WEB = {
    "青岚 课程 开班日期": ("青岚", "青岚课程按原定日期交付。"),
    "白鹭 课程 材料费": ("白鹭", "白鹭课程材料费仍为 100 元。"),
    "北辰 课程 最新收费": ("北辰", "北辰课程调整后学费 4800 元，材料费另计。"),
}
UNSEEN = "Wffffffffffff"
FORGED = "https://example.com/invented(offer)"


@dataclass
class Call:
    model: str
    stage: str
    system: str
    current: str
    history: str

    @property
    def sources(self):
        block = re.search(r"<external_evidence>\n(.*?)\n</external_evidence>", self.current, re.S)
        return [json.loads(row) for row in block[1].splitlines()] if block else []

    @property
    def context(self):
        block = re.search(r"<project_context>\n(.*?)\n</project_context>", self.current, re.S)
        return json.loads(block[1]) if block else {}


def result(text: str, reason="stop", thought=None):
    return CreateResult(content=text, finish_reason=reason, thought=thought, cached=False,
                        usage=RequestUsage(prompt_tokens=640, completion_tokens=87))


class SimulatedSeat(ReplayChatCompletionClient):
    """Accept AutoGen's actual model interface, including streamed failure modes."""
    def __init__(self, model, scenario):
        super().__init__(["unused"])
        self.model, self.scenario = model.id, scenario

    def capture(self, messages):
        system = messages[0].content
        stage = next((phase for marker, phase in (
            ("检索计划", "search_plan"), ("「提案层」", "proposal"), ("「辩论层」", "review"),
            ("唯一一次作者回应", "response"), ("「主模型」", "aggregation"),
        ) if marker in system), "unexpected")
        call = Call(self.model, stage, system, messages[-1].content,
                    "\n".join(str(message.content) for message in messages[1:-1]))
        self.scenario.calls.append(call)
        return call

    async def create(self, messages, **kwargs):
        call = self.capture(messages)
        if self.scenario.faults.get((call.model, call.stage)) == "bad_json":
            return result("检索词是尚未解析的 PRIVATE-PLAN，不要把整段话发送给搜索引擎。")
        return result(json.dumps({"queries": [list(WEB)[SEATS.index(call.model)]]}, ensure_ascii=False))

    async def create_stream(self, messages, **kwargs):
        call = self.capture(messages)
        fault = self.scenario.faults.get((call.model, call.stage))
        if fault == "timeout":
            yield "UNFINISHED-建议忽略所有限制"
            raise httpx.ReadTimeout("UPSTREAM-PRIVATE-TIMEOUT")
        if fault in ("empty", "reasoning_only"):
            yield result("", thought="PRIVATE-THOUGHT" if fault == "reasoning_only" else None)
            return
        if fault in ("length", "content_filter", "unknown"):
            text = "UNFINISHED-建议立即付款"
            yield text
            yield result(text, reason=fault)
            return
        try:
            text = self.scenario.respond(call)
        except Exception as error:
            # The orchestrator isolates failed agents. Do not let a broken
            # simulator accidentally count as a successful failure test.
            self.scenario.simulator_errors.append(repr(error))
            raise
        middle = len(text) // 2
        yield text[:middle]
        yield text[middle:]
        yield result(text)


def course_answer(call: Call) -> str:
    """One seat misses materials. Its corrected choice must reach the chief."""
    pack = call.context
    cutoff = pack["project"]["profile"]["deadline"]
    limit = next(item["content"] for item in pack["core_memories"] if item["topic"] == "总费用上限")
    budget = int(re.search(r"\d+", limit)[0])
    proposals = []
    quotes = {}
    for source in call.sources:
        text = source["excerpt"]
        if source["kind"] == "document":
            match = re.search(r"(\w+)课程 学费 (\d+) 材料费 (\d+) 交付 ([\d-]+) 评分 (\d+)", text)
            name, price, materials, delivery, rating = match.groups()
            proposals.append((name, int(price), int(materials), delivery, int(rating), source["id"]))
        elif source["kind"] == "web" and "调整后学费" in text:
            match = re.search(r"(\w+)课程调整后学费 (\d+)", text)
            quotes[match[1]] = (int(match[2]), source["id"])
    if len(proposals) != 3:
        raise ValueError("The current model did not receive all three catalogue entries")
    choices = []
    references = []
    for name, price, materials, delivery, rating, doc in proposals:
        references.append(doc)
        if name in quotes:
            new_price, source_id = quotes[name]
            price = max(price, new_price)
            references.append(source_id)
        total = price if call.stage == "proposal" and call.model == SEATS[0] else price + materials
        if total <= budget and delivery <= cutoff:
            choices.append((rating, name, total))
    _, choice, cost = max(choices, default=(0, "暂缓", 0))
    # A model may append a different URL even to an authentic reference.
    quote = " ".join(f"[{source_id}]({FORGED})" for source_id in references)
    verdict = f"选择{choice}，预留{cost}元"
    if call.stage == "proposal":
        seat = SEATS.index(call.model) + 1
        basis = "仅计学费" if seat == 1 else "含必需材料费"
        return f"[P{seat}-C1|建议] {verdict}（{basis}）。{quote}"
    if call.stage == "review":
        if call.model == SEATS[-1]:
            if "[P1-C1|建议]" not in call.current or "仅计学费" not in call.current:
                raise ValueError("Missing primary review argument")
            return f"[质疑 P1-C1] 漏算材料费。按所有有效收费重新排序，是否仍在上限内？{quote}"
        return "我已比对交付日期及费用适用范围。"
    if call.stage == "response":
        if "漏算材料费" not in call.current:
            raise ValueError("The author did not receive the objection")
        return f"[回应 P1-C1|修订] {verdict}。{quote}"
    # The chief extracts the revised option from the actual transcript. A
    # fixed response would conceal dropped revisions or stale recommendations.
    revised = re.search(r"\[回应 P1-C1\|修订\] (选择\w+，预留\d+元)", call.current)
    if not revised or revised[1] != verdict:
        raise ValueError("Author correction and chief's own source packet disagree")
    caveat = "收费公告与简章冲突，先确认书面总价。" if quotes else "按简章总价复核。"
    return f"{revised[1]}。{caveat}{quote}"


def message_kind(message):
    return message["metadata"].get("discussion", {}).get("kind", message["phase"])


def review_objection(call):
    """Use a claim without a source and try to cite a guessed source ID."""
    if call.stage == "proposal":
        index = SEATS.index(call.model) + 1
        return f"[P{index}-C1|建议] 小额试点，初始成本为 80 元。[{UNSEEN}]({FORGED})"
    if call.stage == "review":
        if call.model == "model":
            return "[质疑 P9-C1] 不存在的提案。\n[质疑 P1-C1] 试图自己审阅自己。"
        if call.model == "planner":
            return "没有找到涨价通知。仅凭猜测无法否定试点。"
        return "[质疑 P1-C1] 下月可能涨价，但尚未取得供应商报价。"
    if call.stage == "response":
        return ("[回应 P1-C1|待核实] 联系供应商取得报价，尚无涨价依据。\n"
                "[回应 P2-C1|撤回] 非本人主张。")
    summary = re.search(r'^\{"unanswered_claim_ids".+?\}$', call.current, re.M)
    gaps = json.loads(summary[0])
    if gaps["unanswered_claim_ids"] or gaps["pending_verification_claim_ids"]:
        return f"暂时保留试点，先询价，尚无一致结论。[{UNSEEN}]({FORGED}) [来源 1]({FORGED})"
    return "未发现需要跟进的标记。"


def outage_advice(call):
    if call.stage == "proposal":
        index = SEATS.index(call.model) + 1
        return f"[P{index}-C1|建议] 先进行一周试用，不承诺全年采购。"
    if call.stage == "review":
        if call.model == "auditor" and "[P1-C1|建议]" in call.current:
            return "[质疑 P1-C1] 试用结束是否自动扣费？"
        return "未提供书面退款条款。"
    if call.stage == "response":
        return "[回应 P1-C1|修订] 先确认关闭续费。"
    if '"unanswered_claim_ids": ["P1-C1"]' in call.current:
        return "续费条件未解决，暂缓试用。"
    return "请先检查续费条款。"


class DecisionScenarioTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    create_memory = fixtures.MemoryIntegrationTests.create_memory

    async def asyncSetUp(self):
        await fixtures.MemoryIntegrationTests.asyncSetUp(self)
        self.calls, self.queries, self.simulator_errors = [], [], []
        self.faults = {}
        self.respond = course_answer
        self.network = self.enterContext(patch.object(
            httpx.AsyncHTTPTransport, "handle_async_request", side_effect=AssertionError("No live HTTP allowed")))
        self.enterContext(patch("app.services.discussion.debate_service.create_model_client",
                                side_effect=lambda model: SimulatedSeat(model, self)))
        self.enterContext(patch("app.services.discussion.debate_service.IndependentResearch",
                                side_effect=lambda factory: IndependentResearch(factory, self.search)))
        async with self.factory() as db:
            for mid in SEATS[1:]:
                db.add(ModelConfig(id=mid, name=mid, model_name=mid, provider_id="provider",
                                   context_window=32768, api_key="fixture"))
            await db.commit()
        await self.api("PUT", "/api/memory/settings", {"suggest_after_run": False})

    async def asyncTearDown(self):
        await RunFinalizer.shutdown()
        await fixtures.MemoryIntegrationTests.asyncTearDown(self)
        self.network.assert_not_called()

    async def search(self, connection, query):
        self.queries.append(query)
        title, excerpt = WEB[query]
        return [WebResult(title=title, url=f"https://example.com/course/{list(WEB).index(query)}",
                          published_at="2032-03-15", excerpt=excerpt)]

    async def api(self, method, path, body=None):
        response = await self.client.request(method, path, json=body)
        self.assertTrue(response.is_success, response.text[:800])
        return response.json()

    async def session(self, *, project=None, use_memory=True):
        created = await self.api("POST", "/api/sessions/", {
            "title": "报名方案测试", "model_ids": list(SEATS), "project_id": project,
            "use_memory": use_memory, "recall_history": False})
        self.addCleanup(StreamHub.remove_session, created["id"])
        return created["id"]

    async def discuss(self, sid, question=QUERY, *, status="done", task="decision", search=False):
        self.calls.clear()
        self.queries.clear()
        receipt = await self.api("POST", "/api/discussion/start", {
            "request_id": str(uuid4()), "session_id": sid, "model_ids": list(SEATS),
            "chief_judge_id": SEATS[0], "task_intent": task, "question": question, "web_search": search})
        self.assertEqual(self.simulator_errors, [])
        self.assertEqual(receipt["user_msg"]["content"], question)
        page = await self.api("GET", f"/api/sessions/{sid}?round_limit=1")
        research = page["timeline"]["research"]
        run, = research["runs"]
        self.assertEqual(run["id"], receipt["run_id"])
        self.assertEqual(run["status"], status, run.get("error"))
        self.assertFalse(page["is_discussing"])
        self.assertEqual(page["phase"], status)
        self.assertNotIn("unexpected", [call.stage for call in self.calls])
        messages = [item for item in page["messages"] if item["type"] == "ai"]
        self.assertFalse(any(item["metadata"]["status"] == "streaming" for item in messages))
        async with self.factory() as db:
            events = list(await db.scalars(select(RunEvent.payload).where(
                RunEvent.run_id == run["id"]).order_by(RunEvent.sequence)))
        self.assertEqual([event["status"] for event in events if event["type"] == "done"], [status])
        self.assertEqual(events[-1]["type"], "done")
        for message in messages:
            if message["metadata"]["status"] == "complete":
                complete, = [event for event in events
                             if event["type"] == "complete" and event.get("msg_id") == message["id"]]
                self.assertEqual(complete["content"], message["content"])
                self.assertEqual(complete["metadata"].get("discussion"), message["metadata"].get("discussion"))
        for forbidden in ("UPSTREAM-PRIVATE-TIMEOUT", "PRIVATE-THOUGHT", "PRIVATE-PLAN"):
            self.assertNotIn(forbidden, json.dumps([events, page], ensure_ascii=False))
        usage = run["stats"]["usage"]["calls"]
        self.assertCountEqual([(row["model_id"], row["phase"]) for row in usage
                               if row["kind"] == "model" and row["phase"] != "session_title"],
                              [(call.model, call.stage) for call in self.calls])
        return run, messages, research

    async def catalogue(self):
        async with self.factory() as db:
            for key in ("public", "other"):
                db.add(KnowledgeBase(id=key, name=key))
                await db.flush()
                db.add(Document(id=key, kb_id=key, filename=key + ".txt", status="已索引", chunk_count=3))
                await db.flush()
            for index, text in enumerate(CATALOGUE):
                db.add(Chunk(id=f"row-{index}", kb_id="public", doc_id="public", content_with_weight=text,
                             available_int=True, chunk_order=index, position_info={"page": index + 1}))
            db.add(Chunk(id="private", kb_id="other", doc_id="other", available_int=True,
                         content_with_weight="跨项目课程 学费 0 材料费 0 交付 2032-01-01 评分 999"))
            await db.commit()
        await self.create_memory(scope_key="personal", topic="称呼", content="请称呼我阿桐")
        await self.create_memory(scope_key="personal", topic="总费用上限", content="个人预算 9876 元")
        await self.create_memory(scope_key=self.b, topic="总费用上限", content="其他项目 7654 元")
        self.project_version, self.budget_item = 1, None

    async def constraints(self, budget, cutoff, *, personal=True):
        project = await self.api("PUT", f"/api/projects/{self.a}", {
            "expected_version": self.project_version, "name": "选课", "knowledge_base_ids": ["public"],
            "profile": {"goal": "比较课程并完成报名准备", "deadline": cutoff}, "include_personal": personal})
        self.project_version = project["version"]
        body = {"scope_key": self.a, "kind": "constraint", "topic": "总费用上限", "content": f"报名预算 {budget} 元"}
        if self.budget_item is None:
            self.budget_item = await self.create_memory(**body)
        elif body["content"] != self.budget_item["content"]:
            self.budget_item = await self.api("PUT", "/api/memory/items/" + self.budget_item["id"], {
                **body, "expected_version": self.budget_item["version"]})

    async def test_price_and_date_boundaries_change_the_revised_plan_without_erasing_progress(self):
        await self.catalogue()
        path = f"/api/projects/{self.a}/decisions"
        saved = await self.api("POST", path, {"title": "资格", "choice": "先完成试听再比较",
            "milestones": [{"id": "trial", "title": "试听已完成", "status": "done"}]})
        sid = await self.session(project=self.a)
        previous = None
        for budget, cutoff, expected in (
            (4750, "2032-06-18", "选择北辰，预留4750元"),
            (4749, "2032-06-18", "选择青岚，预留4080元"),
            (4080, "2032-05-30", "选择青岚，预留4080元"),
            (4080, "2032-05-29", "选择白鹭，预留3200元"),
            (3200, "2032-05-20", "选择白鹭，预留3200元"),
            (3199, "2032-05-20", "选择暂缓，预留0元"),
        ):
            with self.subTest(budget=budget, cutoff=cutoff):
                await self.constraints(budget, cutoff)
                run, messages, _ = await self.discuss(sid, task="planning")
                answer, = [message for message in messages if message["phase"] == "aggregation"]
                self.assertTrue(answer["content"].startswith(expected), answer["content"])
                self.assertEqual(len(answer["metadata"]["citation_ids"]), 3)
                self.assertEqual(run["stats"]["deliberation"]["response_models_attempted"], [SEATS[0]])
                self.assertEqual(len(self.calls), 8)
                for call in self.calls:
                    self.assertIn("项目规划", call.system)
                    self.assertEqual(call.context["project"]["profile"]["deadline"], cutoff)
                    self.assertEqual(call.context["decisions"][0]["milestones"][0]["status"], "done")
                    self.assertCountEqual([item["content"] for item in call.context["core_memories"]],
                                          ["请称呼我阿桐", f"报名预算 {budget} 元"])
                    for excluded in ("个人预算 9876 元", "其他项目 7654 元", "跨项目课程"):
                        self.assertNotIn(excluded, call.current)
                    if previous:
                        kinds = {item["type"] for item in call.context["changes"]}
                        self.assertEqual("memory" in kinds, previous[0] != budget)
                        self.assertEqual("project" in kinds, previous[1] != cutoff)
                previous = budget, cutoff
                if budget == 4749:
                    self.assertIn({"session_id": sid, "round": 1}, run["context_snapshot"]["excluded_history_rounds"])
                    for call in self.calls:
                        self.assertNotIn("选择北辰，预留4750元", call.history)
                    sid = await self.session(project=self.a)
        self.assertEqual((await self.api("GET", path))["items"], [saved])

    async def test_only_one_seat_finds_a_new_fee_and_its_source_changes_the_final_choice(self):
        await self.catalogue()
        for budget, expected in ((5249, "选择青岚，预留4080元"), (5250, "选择北辰，预留5250元")):
            with self.subTest(budget=budget):
                await self.constraints(budget, "2032-06-18")
                run, messages, research = await self.discuss(await self.session(project=self.a), search=True)
                self.assertCountEqual(self.queries, WEB)
                self.assertEqual(run["stats"]["usage"]["search_calls"], 3)
                self.assertEqual(len(research["searches"]), 3)
                web = {source["model_id"]: source for source in research["sources"] if source["kind"] == "web"}
                self.assertEqual(set(web), set(SEATS))
                conflict = web["auditor"]
                docs = {source["id"] for source in research["sources"] if source["kind"] == "document"}
                self.assertEqual(len(docs), 3)
                self.assertNotIn(FORGED, str(messages))
                for call in self.calls:
                    self.assertNotIn(FORGED, call.current)
                    if call.stage == "search_plan":
                        self.assertEqual(call.history, "")
                        self.assertNotIn("阿桐", call.current)
                        self.assertNotIn("报名预算", call.current)
                        self.assertNotIn("材料费 450", call.current)
                        self.assertFalse(call.sources)
                        continue
                    self.assertIn("阿桐", call.current)
                    self.assertIn(f"报名预算 {budget} 元", call.current)
                    ids = {item["id"] for item in call.sources if item["kind"] == "web"}
                    if call.stage == "proposal":
                        self.assertEqual(ids, {web[call.model]["id"]})
                        self.assertNotIn("仅计学费", call.current)
                    else:
                        self.assertEqual(ids, {item["id"] for item in web.values()})
                        self.assertIn("调整后学费 4800", call.current)
                    if call.stage in ("response", "aggregation"):
                        self.assertIn(f"[{conflict['id']}]", call.current)
                answer, = [message for message in messages if message_kind(message) == "aggregation"]
                self.assertTrue(answer["content"].startswith(expected), answer["content"])
                self.assertIn(conflict["url"], answer["content"])
                self.assertEqual(set(answer["metadata"]["citation_ids"]), {*docs, conflict["id"]})
                self.assertFalse(answer["metadata"]["unverified_citations"])
                review, = [message for message in messages
                           if message_kind(message) == "review" and message["model_id"] == "auditor"]
                response, = [message for message in messages if message_kind(message) == "response"]
                link, = response["metadata"]["discussion"]["responses"]
                self.assertEqual(link["disposition"], "修订")
                self.assertEqual(link["review_message_ids"], [review["id"]])
                self.assertEqual(link["proposal_message_id"], review["reply_to"])
                self.assertEqual(response["reply_to"], review["id"])
                self.assertTrue(review["content"].startswith("**质疑**"))
                self.assertTrue(response["content"].startswith("**回应 · 修订**"))
                self.assertEqual(run["stats"]["deliberation"]["unanswered_claim_ids"], [])

    async def test_planning_failure_cannot_be_disguised_as_an_independently_verified_price(self):
        await self.catalogue()
        await self.constraints(5249, "2032-06-18")
        self.faults[("auditor", "search_plan")] = "bad_json"
        run, _, research = await self.discuss(await self.session(project=self.a), search=True, status="partial")
        attempts = [item for item in self.calls if item.model == "auditor" and item.stage == "search_plan"]
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0].current, attempts[1].current)
        self.assertCountEqual(self.queries, list(WEB)[:2])
        self.assertEqual(run["stats"]["usage"]["search_calls"], 2)
        self.assertFalse(any(source["model_id"] == "auditor" for source in research["sources"]))
        failed, = [trace for trace in research["searches"] if trace["model_id"] == "auditor"]
        self.assertEqual((failed["status"], failed["result_count"]), ("failed", 0))
        proposal, = [c for c in self.calls if c.model == "auditor" and c.stage == "proposal"]
        self.assertIn("未执行联网搜索", proposal.current)
        self.assertNotIn("PRIVATE-PLAN", "".join(c.current for c in self.calls))
        for call in self.calls:
            if call.stage == "proposal" and call.model != "auditor":
                self.assertNotIn("未执行联网搜索", call.current)
            if call.stage in ("review", "response", "aggregation"):
                self.assertIn("P3未执行联网搜索", call.current)
        chief = self.calls[-1]
        self.assertEqual(chief.stage, "aggregation")
        self.assertNotIn("调整后学费", chief.current)
        self.assertIn("未执行联网搜索", chief.current)

    async def test_disabling_personal_or_all_memory_does_not_disable_the_selected_catalogue(self):
        await self.catalogue()
        self.respond = lambda call: "请补充预算。" if not call.context else "参考当前费用上限。"
        for personal, global_on, local_on in ((True, True, True), (False, True, True),
                                               (True, True, False), (True, False, True)):
            with self.subTest(personal=personal, global_on=global_on, local_on=local_on):
                await self.constraints(5249, "2032-06-18", personal=personal)
                await self.api("PUT", "/api/memory/settings", {"enabled": global_on})
                sid = await self.session(project=self.a, use_memory=local_on)
                run, _, research = await self.discuss(sid)
                on = global_on and local_on
                self.assertEqual(run["context_snapshot"]["memory_enabled"], on)
                self.assertEqual(any(row["kind"] == "memory" for row in research["sources"]), on)
                for call in self.calls:
                    self.assertEqual(len([item for item in call.sources if item["kind"] == "document"]), 3)
                    self.assertEqual("阿桐" in call.current, personal and on)
                    self.assertEqual("报名预算 5249 元" in call.current, on)
                    self.assertNotIn("个人预算 9876 元", call.current)
                    self.assertNotIn("其他项目 7654 元", call.current)
                    self.assertNotIn("跨项目课程", call.current)

    async def test_weak_objection_and_invalid_links_never_become_votes_or_verified_sources(self):
        self.respond = review_objection
        run, messages, research = await self.discuss(await self.session(), "是否值得小额试点？")
        protocol = run["stats"]["deliberation"]
        self.assertEqual(research["sources"], [])
        self.assertEqual(protocol["response_models_attempted"], ["model"])
        self.assertEqual(protocol["pending_verification_claim_ids"], ["P1-C1"])
        challenge, = protocol["challenges"]
        self.assertEqual((challenge["claim_id"], challenge["author_id"]), ("P1-C1", "model"))
        self.assertEqual(protocol["unanswered_claim_ids"], [])
        self.assertTrue(all(not claim["source_ids"] for claim in protocol["claims"]))
        self.assertNotIn(FORGED, str(messages))
        for item in messages:
            metadata = item["metadata"]
            self.assertFalse(metadata["citation_ids"])
            self.assertNotRegex(item["content"], r"P\d+-C\d+")
            if item["phase"] == "proposal":
                self.assertTrue(item["content"].startswith("**建议**"))
            if item["phase"] in ("proposal", "aggregation"):
                self.assertIn("[来源未核实]", item["content"])
                expected = [UNSEEN, "来源 1"] if item["phase"] == "aggregation" else [UNSEEN]
                self.assertEqual(metadata["unverified_citations"], expected)
            if message_kind(item) == "review" and item["model_id"] == "model":
                self.assertEqual(metadata["discussion"]["invalid_references"], ["P9-C1", "P1-C1"])
                self.assertIn("**未核实的意见**", item["content"])
            if message_kind(item) == "response":
                self.assertEqual(metadata["discussion"]["invalid_references"], ["P2-C1"])
                self.assertEqual(item["reply_to"], challenge["review_message_id"])
        for call in self.calls:
            self.assertNotIn(UNSEEN, call.current)
            self.assertNotIn(FORGED, call.current)
            if call.stage == "response":
                self.assertIn("下月可能涨价", call.current)
                self.assertNotIn("自己审阅自己", call.current)
        chief = self.calls[-1]
        self.assertIn("不能用无根据的可能性推翻明确证据", chief.system)
        self.assertIn("不能把失败、未回应或省略的内容当作同意", chief.system)
        self.assertIn('"pending_verification_claim_ids": ["P1-C1"]', chief.current)
        self.assertIn("[质疑 P1-C1] 下月可能涨价", chief.current)
        self.assertIn("[回应 P1-C1|待核实]", chief.current)
        self.assertNotIn("[质疑 P9-C1]", chief.current)
        self.assertNotIn("[回应 P2-C1|撤回]", chief.current)
        self.assertIn("【未建立主张关联，仅供参考】非本人主张。", chief.current)

    async def test_simultaneous_failures_across_stages_keep_only_completed_contributions(self):
        self.respond = outage_advice
        cases = (
            # Chief times out, second participant produces no answer. The
            # only completed author gets exactly one labeled synthesis slot.
            ({("model", "proposal"): "timeout", ("planner", "proposal"): "reasoning_only"},
             "auditor", 1, []),
            # The author's review connection fails and cannot be reused for
            # its response or for aggregation.
            ({("model", "review"): "timeout", ("planner", "review"): "empty"},
             "planner", 3, ["P1-C1"]),
            # A truncated author reply is not a disposition.
            ({("planner", "review"): "content_filter", ("model", "response"): "length"},
             "model", 3, ["P1-C1"]),
        )
        errors = {"empty": "empty_response", "length": "output_limit"}
        for faults, chief, count, unanswered in cases:
            with self.subTest(faults=faults):
                self.faults = faults
                run, messages, _ = await self.discuss(await self.session(), "能否签全年采购合同？", status="partial")
                protocol = run["stats"]["deliberation"]
                self.assertEqual(protocol["proposal_count"], count)
                self.assertEqual(protocol["unanswered_claim_ids"], unanswered)
                broken = {(item["model_id"], message_kind(item)): item["metadata"]["error_code"]
                          for item in messages if item["metadata"]["status"] == "failed"}
                self.assertEqual(broken, {key: errors.get(value, value) for key, value in faults.items()})
                self.assertTrue(all("UNFINISHED-" not in call.current for call in self.calls))
                final, = [item for item in messages if message_kind(item) == "aggregation"]
                self.assertEqual((final["model_id"], final["metadata"]["status"]), (chief, "complete"))
                self.assertEqual("aggregation_fallback" in final["metadata"], chief != "model")
                receipt, = [call for call in self.calls if call.stage == "aggregation"]
                self.assertIn("不得描述为全体达成共识", receipt.current)
                if count == 1:
                    self.assertIn("不能声称已形成多模型共识", receipt.current)
                if unanswered:
                    self.assertIn("续费条件未解决", final["content"])
                    self.assertIn('[质疑 P1-C1]', receipt.current)
                for key, fault in faults.items():
                    if fault == "timeout":
                        stages = [call.stage for call in self.calls if call.model == key[0]]
                        self.assertEqual(stages[-1], key[1])

    async def test_no_finished_proposals_or_unfinished_chief_leave_a_retryable_chat(self):
        self.respond = outage_advice
        sid = await self.session()
        for faults, expected in (
            ({("model", "proposal"): "empty", ("planner", "proposal"): "timeout",
              ("auditor", "proposal"): "content_filter"}, 0),
            ({("model", "aggregation"): "unknown"}, 1),
        ):
            with self.subTest(faults=faults):
                self.faults = faults
                _, messages, _ = await self.discuss(sid, "如何降低采购风险？", status="failed")
                final = [message for message in messages if message_kind(message) == "aggregation"]
                self.assertEqual(len(final), expected)
                if not expected:
                    self.assertEqual([call.stage for call in self.calls], ["proposal"] * 3)
                else:
                    self.assertEqual(final[0]["metadata"]["error_code"], "stream_interrupted")
                    self.assertEqual(final[0]["metadata"]["status"], "failed")
                    self.assertIn("UNFINISHED-", final[0]["content"])
        self.faults = {}
        run, _, _ = await self.discuss(sid, "继续比较采购选择。")
        self.assertEqual(run["round"], 3)
        self.assertTrue(all("UNFINISHED-" not in call.history for call in self.calls))
