"""A desktop close check covers pending work in every local conversation."""
import unittest

from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.main import create_app
from app.models.orm import Session
from app.routers.discussion_cancel import CancelRequest, cancel_discussion
from app.services.discussion.runs import begin_run
from tests import test_runs as fixtures


class WorkspaceActivityTests(unittest.IsolatedAsyncioTestCase):
    mysql = False
    asyncSetUp = fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = fixtures.RunReliabilityTests.asyncTearDown
    start = fixtures.RunReliabilityTests.start
    finish = fixtures.RunReliabilityTests.finish

    async def test_activity_includes_other_sessions_until_cancellation_is_saved(self):
        async def local_db():
            async with self.factory() as db:
                yield db

        app = create_app()
        app.dependency_overrides[get_db] = local_db
        async with self.factory() as db:
            db.add(Session(id="idle", title="PRIVATE_TITLE"))
            await db.commit()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            async def check(expected: bool):
                response = await client.get("/api/sessions/activity")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.json(), {"active": expected})

            await check(False)
            for mode in ("discussion", "single"):
                receipt, _ = await self.start(mode=mode)
                run_id = receipt["run_id"]
                await check(True)
                async with self.factory() as db:
                    await begin_run(db, run_id)
                    await check(True)
                    await cancel_discussion("session", CancelRequest(run_id=run_id), db)
                await check(True)
                await self.finish(run_id, "cancelled")
                await check(False)
