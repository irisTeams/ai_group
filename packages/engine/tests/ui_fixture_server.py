"""Disposable API for browser acceptance tests. Never uses configured MySQL or paid APIs."""
import argparse
import asyncio
import json
import os
import re
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

os.environ["AI_GROUP_SKIP_ENV"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from autogen_core.models import CreateResult, RequestUsage
from autogen_ext.models.replay import ReplayChatCompletionClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.core.database as database
from app.main import create_app
from app.models.memory import MemoryInput, ProjectInput, ProjectSession
from app.models.orm import ModelConfig, ModelProvider, Session, SessionMessage
from app.models.web_search import WebResult
from app.repositories.memory import save_memory, save_project
import app.routers.single_chat as single_chat
import app.routers.web_search as web_search
import app.services.discussion.debate_service as debate
import app.services.projects.memory_candidates as candidates
import app.services.web_search.research as research
import app.services.sessions.titles as titles

inputs = []
stream_gates = {}


class FixtureModel(ReplayChatCompletionClient):
    def __init__(self, model):
        super().__init__(["fixture answer"], model_info={"vision": True, "function_calling": False, "json_output": False, "family": "unknown", "structured_output": False})
        self.name = model.name

    async def create(self, messages, **kwargs):
        content = str(messages)
        inputs.append({"model": self.name, "input": content, "method": "create"})
        if "first_question" in content:
            question = json.loads(messages[-1].content)["first_question"]
            await asyncio.sleep(8 if "标题异步验证" in question else .1)
            return CreateResult(finish_reason="stop", content="学习安排与预算规划",
                                usage=RequestUsage(prompt_tokens=80, completion_tokens=10), cached=False)
        elif "user_messages" in content:
            data = json.loads(messages[-1].content)
            message = data["user_messages"][-1]
            result = {"memories": [{"topic": "学习节奏", "kind": "preference", "content": "优先安排基础课程", "source_message_id": message["id"], "quote": message["content"][:20]}]}
        else:
            result = {"queries": ["课程费用 官方" if "甲" in self.name else "课程风险 官方"]}
        return CreateResult(finish_reason="stop", content=json.dumps(result, ensure_ascii=False), usage=RequestUsage(prompt_tokens=80, completion_tokens=25), cached=False)

    async def create_stream(self, messages, **kwargs):
        content = str(messages)
        inputs.append({"model": self.name, "input": content, "method": "stream"})
        raw = "\n".join(message.content for message in messages if isinstance(message.content, str))
        gate_key = re.search(r"lifecycle-fixture-[a-f0-9]+", raw)
        gate = stream_gates.get(gate_key[0]) if gate_key else None
        if gate and "「提案层」" in messages[0].content:
            yield "已生成的部分分析🙂。"
            gate["entered"] += 1
            # Deliberately ignore the token: the production boundary must reject
            # a provider's late reply after the other browser sends stop.
            await gate["release"].wait()
        available = list(dict.fromkeys(re.findall(r'"id":\s*"([WDMH][a-f0-9]{12})"', raw)))
        ids = [next((item for item in available if item.startswith(kind)), None) for kind in ("D", "M", "W", "H")]
        ids = [item for item in ids if item]
        reply = "建议先完成基础课程，每周安排两次学习，并在两周后检查进展。\n\n依据当前约束控制预算，课程实际费用仍需核实。" + " ".join(f"[{item}]" for item in ids)
        if "本轮校验质疑回应" in raw:
            system = messages[0].content
            if "唯一一次作者回应" in system:
                own = "P1-C1" if "甲" in self.name else "P2-C1"
                reply = f"[回应 {own}|待核实] 需要补充材料费用的官方说明，暂缓付费。"
            elif "「提案层」" in system:
                prefix = re.search(r"\[(P\d+)-C1\|事实\]", system)[1]
                reply = f"[{prefix}-C1|建议] 先比较课程总费用，再决定是否付费。"
            elif "「辩论层」" in system:
                other = "P2-C1" if "甲" in self.name else "P1-C1"
                reply = f"[质疑 {other}] 是否包含材料费用？这会影响预算。"
            else:
                reply = "材料费用尚待核实，建议先保留预算，取得官方说明后再决定。"
        stopped = re.search(r"finish-fixture-(content_filter|length)", raw)
        if stopped:
            reply = "供应商中止前已返回的部分内容。"
        for start in range(0, len(reply), 10):
            await asyncio.sleep(.05)
            yield reply[start:start + 10]
        yield CreateResult(finish_reason=stopped[1] if stopped else "stop", content=reply,
                           usage=RequestUsage(prompt_tokens=200, completion_tokens=60), cached=False)


async def fake_search(connection, query):
    await asyncio.sleep(.15)
    return [WebResult(title="模拟课程官方资料 · " + query, url="https://example.com/course", excerpt="示例课程包含十个章节；此内容仅用于界面测试，不是实际搜索结果。")]


async def main(port):
    with tempfile.TemporaryDirectory(prefix="ai-group-ui-") as folder:
        engine = create_async_engine("sqlite+aiosqlite:///" + Path(folder, "test.db").as_posix())
        factory = async_sessionmaker(engine, expire_on_commit=False)
        database.AsyncSessionLocal = factory
        single_chat.create_model_client = FixtureModel
        debate.create_model_client = FixtureModel
        candidates.create_model_client = FixtureModel
        titles.create_model_client = FixtureModel
        original_research = research.IndependentResearch

        class FixtureResearch(original_research):
            def __init__(self, db_factory):
                super().__init__(db_factory, fake_search)

        single_chat.IndependentResearch = FixtureResearch
        debate.IndependentResearch = FixtureResearch
        # Even settings probes must stay offline in browser tests.
        web_search.search_web = fake_search
        app = create_app()

        @asynccontextmanager
        async def lifespan(_):
            async with engine.begin() as connection:
                await connection.run_sync(database.Base.metadata.create_all)
            async with factory() as db:
                db.add(ModelProvider(id="fixture-provider", name="本地模拟供应商", api_base="http://127.0.0.1:1/v1"))
                await db.flush()
                for index, name in enumerate(("研究模型甲", "研究模型乙")):
                    db.add(ModelConfig(id=f"fixture-model-{index}", name=name, model_name="fixture", provider_id="fixture-provider", api_key="local-fixture-only", context_window=65536, is_chief_judge=index == 0, accepts_image=True))
                project = await save_project(db, ProjectInput(name="职业转型计划", profile={"goal": "六个月内完成基础课程和作品集", "constraints": "预算不超过 7300 元，每周最多五小时", "unknowns": "需要核实课程的实际费用"}))
                await save_memory(db, MemoryInput(scope_key=project.id, topic="学习预算", kind="constraint", content="预算不超过 7300 元"))
                await save_memory(db, MemoryInput(scope_key=project.id, topic="学习预算", kind="constraint", content="预算调整为 5100 元", status="candidate"))
                db.add(Session(id="fixture-session", title="课程选择与学习安排", model_ids=["fixture-model-0", "fixture-model-1"], message_count=1))
                await db.flush()
                db.add(ProjectSession(session_id="fixture-session", project_id=project.id))
                db.add(SessionMessage(id="fixture-message", session_id="fixture-session", type="user", content="请帮我安排基础课程，优先确保每周学习负担可持续。", round=1))
                await db.commit()
            yield
            await titles.SessionTitleTasks.shutdown()
            await engine.dispose()

        async def get_db():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except BaseException:
                    await db.rollback()
                    raise

        app.router.lifespan_context = lifespan
        app.dependency_overrides[database.get_db] = get_db

        @app.get("/__test/inputs")
        async def captured_inputs():
            return inputs

        @app.post("/__test/gates/{key}")
        async def create_gate(key: str):
            stream_gates[key] = {"entered": 0, "release": asyncio.Event()}
            return {"ready": True}

        @app.get("/__test/gates/{key}")
        async def read_gate(key: str):
            return {"entered": stream_gates[key]["entered"]}

        @app.post("/__test/gates/{key}/release")
        async def release_gate(key: str):
            stream_gates[key]["release"].set()
            return {"released": True}

        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        print(f"Disposable UI fixture listening on 127.0.0.1:{port}", flush=True)
        await uvicorn.Server(config).serve()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18001)
    asyncio.run(main(parser.parse_args().port))
