"""Exercise protected storage, upgrade rollback and offline workspace recovery without live data."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.dialects import mysql, sqlite
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import database, workspace_keys
from app.core.startup import startup_exit_code
from app.core.workspace import (
    KEY_TABLES, PORTABLE_VERSION, PROTECTED_VERSION, WorkspaceBusyError, WorkspaceKeyError, workspace_lock,
)
from app.main import create_app
from app.models.orm import ModelConfig, ModelProvider, EmbeddingConfig, RerankConfig
from app.models.research import SearchConfig
from recover_workspace import recover_workspace


class CredentialStorageTests(unittest.TestCase):
    def test_other_dialects_keep_their_own_storage(self):
        api_key = workspace_keys.ApiKey()
        with patch.object(workspace_keys, "WORKSPACE_VERSION", PORTABLE_VERSION):
            for dialect in (mysql.dialect(), sqlite.dialect()):
                self.assertEqual(api_key.process_bind_param("fixture", dialect), "fixture")
                self.assertEqual(api_key.process_result_value("fixture", dialect), "fixture")
            with self.assertRaises(WorkspaceKeyError):
                api_key.process_result_value(b"not-portable", sqlite.dialect())
        self.assertEqual(api_key.process_bind_param("fixture", mysql.dialect()), "fixture")

    def test_failed_protection_never_returns_the_input(self):
        with patch.object(workspace_keys, "WORKSPACE_VERSION", PROTECTED_VERSION), \
                patch.object(workspace_keys, "_dpapi", side_effect=OSError()):
            api_key = workspace_keys.ApiKey()
            for method, data in ((api_key.process_bind_param, "fixture"),
                                 (api_key.process_result_value, b"fixture"),
                                 (api_key.process_result_value, "fixture")):
                with self.assertRaises(WorkspaceKeyError) as caught:
                    method(data, sqlite.dialect())
                self.assertNotIn("fixture", str(caught.exception))
                self.assertEqual(startup_exit_code(caught.exception), 27)


@unittest.skipUnless(os.name == "nt", "Requires Windows user-scoped DPAPI")
class WindowsWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        create_app()
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.folder / "workspace.db"
        self.engine = create_async_engine("sqlite+aiosqlite:///" + self.file.as_posix(), hide_parameters=True)
        self.addAsyncCleanup(self.engine.dispose)
        self.enterContext(patch.multiple(database, engine=self.engine, _sqlite=True))
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as db:
            await db.exec_driver_sql("PRAGMA journal_mode=WAL")
            await db.exec_driver_sql("PRAGMA secure_delete=OFF")
            await db.run_sync(database.Base.metadata.create_all)
            await db.exec_driver_sql(f"PRAGMA user_version={PORTABLE_VERSION}")
        self.keys = ["fixture-long-" + "x" * 499, "密钥🔑" * 110, "fixture-rerank", "fixture-search"]
        self.models = (ModelConfig, EmbeddingConfig, RerankConfig, SearchConfig)
        with patch.object(workspace_keys, "WORKSPACE_VERSION", PORTABLE_VERSION):
            async with self.sessions.begin() as db:
                db.add(ModelProvider(id="provider", name="fixture"))
                db.add(ModelConfig(id="row", provider_id="provider", name="test", api_key=self.keys[0]))
                db.add(EmbeddingConfig(id="row", name="test", api_key=self.keys[1]))
                db.add(RerankConfig(id="row", name="test", api_key=self.keys[2]))
                db.add(SearchConfig(id="row", api_key=self.keys[3]))
                db.add(SearchConfig(id="empty", api_key=""))
                db.add(SearchConfig(id="gone", api_key="fixture-historical-" + "z" * 1024))
        async with self.engine.begin() as db:
            await db.exec_driver_sql("DELETE FROM search_configs WHERE id='gone'")

    def raw(self):
        with closing(sqlite3.connect(self.file)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            return version, [db.execute(f"SELECT api_key FROM {table} WHERE id='row'").fetchone()[0]
                             for table in KEY_TABLES]

    async def read(self):
        async with self.sessions() as db:
            return [(await db.get(model, "row")).api_key for model in self.models]

    async def test_upgrade_clears_old_pages_updates_and_reopens(self):
        self.assertEqual(self.raw(), (PORTABLE_VERSION, self.keys))
        await database.init_db()
        before = self.raw()
        self.assertEqual(before[0], PROTECTED_VERSION)
        self.assertTrue(all(isinstance(value, bytes) for value in before[1]))
        self.assertGreater(len(before[1][0]), 512)
        self.assertEqual(await self.read(), self.keys)
        for path in self.folder.glob("workspace.db*"):
            image = path.read_bytes()
            for key in self.keys + ["fixture-historical-"]:
                self.assertNotIn(key.encode(), image)
        await self.engine.dispose()
        await database.init_db()
        self.assertEqual(self.raw(), before)
        async with self.sessions.begin() as db:
            (await db.get(ModelConfig, "row")).api_key = "fixture-next"
            (await db.get(SearchConfig, "row")).api_key = ""
            self.assertEqual(await db.scalar(select(SearchConfig.api_key).where(SearchConfig.id == "empty")), "")
        await self.engine.dispose()
        await database.init_db()
        self.assertEqual(await self.read(), ["fixture-next", *self.keys[1:3], ""])
        self.assertEqual(self.raw()[1][-1], "")
        self.assertNotIn(b"fixture-next", self.file.read_bytes())

    async def test_wrong_account_and_invalid_storage_leave_credentials_intact(self):
        await database.init_db()
        before = self.raw()
        with patch.object(workspace_keys, "_dpapi", side_effect=WorkspaceKeyError()):
            with self.assertRaises(WorkspaceKeyError):
                await database.init_db()
            self.assertEqual(self.raw(), before)
        for invalid in (b"invalid", "unexpected text"):
            async with self.engine.begin() as db:
                await db.exec_driver_sql("UPDATE model_configs SET api_key=?", (invalid,))
            with self.assertRaises(WorkspaceKeyError):
                await database.init_db()
            self.assertEqual(self.raw()[1][0], invalid)

    async def test_failed_upgrade_rolls_back_and_failed_cleanup_resumes(self):
        protect = workspace_keys._protect

        def interrupted(value):
            if value == self.keys[-1]:
                raise WorkspaceKeyError()
            return protect(value)

        with patch.object(workspace_keys, "_protect", interrupted), self.assertRaises(WorkspaceKeyError):
            await database.init_db()
        self.assertEqual(self.raw(), (PORTABLE_VERSION, self.keys))
        with patch.object(database, "clean_old_pages", side_effect=OSError()), self.assertRaises(OSError):
            await database.init_db()
        protected = self.raw()
        self.assertEqual(protected[0], PROTECTED_VERSION)
        await self.engine.dispose()
        await database.init_db()
        self.assertEqual(self.raw(), protected)
        with patch.object(database, "clean_old_pages", side_effect=AssertionError):
            await database.init_db()
        self.assertEqual(await self.read(), self.keys)


class OfflineRecoveryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / "原 工作区#1"
        self.source.mkdir()
        self.output = root / "副本 %2"
        self.db = self.enterContext(closing(sqlite3.connect(self.source / "workspace.db")))
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA wal_autocheckpoint=0")
        self.db.execute("PRAGMA secure_delete=OFF")
        self.db.execute(f"PRAGMA user_version={PROTECTED_VERSION}")
        for table in KEY_TABLES:
            self.db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, api_key VARCHAR(512))")
            self.db.execute(f"INSERT INTO {table} VALUES (1, ?)", (b"foreign-account",))
            self.db.execute(f"INSERT INTO {table} VALUES (2, ?)", ("fixture-forgotten-" + "x" * 4096,))
            self.db.execute(f"DELETE FROM {table} WHERE id=2")
        self.db.execute("CREATE TABLE sessions(title TEXT)")
        self.db.execute("INSERT INTO sessions VALUES('kept')")
        self.db.execute("CREATE TABLE chat_attachments(data BLOB)")
        self.db.execute("INSERT INTO chat_attachments VALUES(?)", (b"attachment",))
        self.db.execute("CREATE TABLE document_indexes(source BLOB)")
        self.db.execute("INSERT INTO document_indexes VALUES(?)", (b"document",))
        self.db.commit()

    def test_recovers_committed_wal_and_original_files_without_keys_or_stale_pages(self):
        self.assertGreater((self.source / "workspace.db-wal").stat().st_size, 0)
        original = (self.source / "workspace.db").read_bytes()
        recover_workspace(self.source, self.output)
        self.assertEqual((self.source / "workspace.db").read_bytes(), original)
        self.assertEqual(self.db.execute("SELECT api_key FROM search_configs").fetchone(), (b"foreign-account",))
        db_file = self.output / "workspace.db"
        self.assertEqual(list(self.output.iterdir()), [db_file])
        self.assertNotIn(b"fixture-forgotten", db_file.read_bytes())
        self.assertNotIn(b"foreign-account", db_file.read_bytes())
        with closing(sqlite3.connect(db_file)) as copy:
            for table in KEY_TABLES:
                self.assertEqual(copy.execute(f"SELECT api_key FROM {table}").fetchall(), [("",)])
            self.assertEqual(copy.execute("PRAGMA user_version").fetchone()[0], PORTABLE_VERSION)
            self.assertEqual(copy.execute("SELECT * FROM sessions").fetchone(), ("kept",))
            self.assertEqual(copy.execute("SELECT * FROM chat_attachments").fetchone(), (b"attachment",))
            self.assertEqual(copy.execute("SELECT * FROM document_indexes").fetchone(), (b"document",))

    def test_no_overwrite_or_partial_output(self):
        with workspace_lock(self.source), self.assertRaises(WorkspaceBusyError):
            recover_workspace(self.source, self.output)
        for destination in (self.source, self.source / "nested", self.source.parent):
            with self.assertRaises(ValueError):
                recover_workspace(self.source, destination)
        self.db.execute("PRAGMA user_version=999")
        with self.assertRaises(ValueError):
            recover_workspace(self.source, self.output)
        self.assertFalse(self.output.exists())
