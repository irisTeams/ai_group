"""Optional checks against disposable MySQL schemas; never modify the workspace DB."""
import os
from pathlib import Path
import re
import unittest

from sqlalchemy import inspect, text

from app.models.run_budget import BudgetSettings, RunUsage
from app.services.discussion.budget import capture_budget
from tests import test_budgets as budget_fixtures
from tests import test_runs as run_fixtures


@unittest.skipUnless(os.environ.get("RUN_MYSQL_CONCURRENCY") == "1", "Set RUN_MYSQL_CONCURRENCY=1 for isolated MySQL")
class MySQLBudgetTests(unittest.IsolatedAsyncioTestCase):
    mysql = True
    asyncSetUp = run_fixtures.RunReliabilityTests.asyncSetUp
    asyncTearDown = run_fixtures.RunReliabilityTests.asyncTearDown
    ledger = budget_fixtures.BudgetTests.ledger
    rows = budget_fixtures.BudgetTests.rows
    test_parallel_reservations = budget_fixtures.BudgetTests.test_parallel_wrappers_cannot_both_spend_the_last_token_reservation

    async def test_migrations_018_and_021_match_runtime_tables_and_are_repeatable(self):
        assert re.fullmatch(r"ai_group_test_[a-f0-9]{32}", self.schema)
        assert self.engine.url.database == self.schema
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        async def apply(db, name):
            sql = (migrations / name).read_text(encoding="utf-8")
            sql = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
            for statement in sql.split(";"):
                if statement.strip():
                    await db.execute(text(statement))

        async with self.engine.begin() as db:
            await db.execute(text("DROP TABLE run_usage"))
            await db.execute(text("DROP TABLE budget_settings"))
            # Upgrade an existing 018 row. The enforce_limits column arrives in 021.
            await apply(db, "018_run_budgets.sql")
            await db.execute(text("INSERT INTO budget_settings (id, max_model_calls, max_search_calls) "
                                  "VALUES ('default', 8, 4)"))
            for _ in range(2):
                await apply(db, "018_run_budgets.sql")
                await apply(db, "021_attachment_reading.sql")
            for model in (RunUsage, BudgetSettings):
                actual = await db.run_sync(lambda connection: inspect(connection).get_columns(model.__tablename__))
                self.assertEqual({item["name"] for item in actual}, set(model.__table__.columns.keys()))
        async with self.factory() as db:
            snapshot = await capture_budget(db, 2, "discussion", True)
        self.assertTrue(snapshot["enforce_limits"])
        self.assertEqual(snapshot["max_search_calls"], 4)
        self.assertEqual(snapshot["core_model_calls"], 7)
        self.assertEqual(snapshot["max_model_calls"], 8)
