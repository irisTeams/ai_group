from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import privacy
from tools.release import notices


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.object(privacy, "ROOT", self.root))
        # Avoid inheriting a parent repo's alternate index from a Git hook.
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.enterContext(redirect_stdout(StringIO()))
        privacy.git("init", "-q")

    def stage(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        privacy.git("add", "--", name)
        return path

    def test_hidden_files_and_backups(self):
        for path in ["config/.npmrc", ".pypirc", "credentials.json", "cloud/service-account-prod.json",
                     "cert.PEM", ".env.local", "config/.aws/credentials", "records.sqlite-wal",
                     "workspace.db.bak", "browser.har", "archive.sql.gz", "uploads/client.pdf"]:
            with self.subTest(path=path):
                self.assertTrue(privacy.private_path(path))
        self.assertFalse(privacy.private_path("apps/api/.env.example"))

    def test_staged_secret_is_detected_without_quoting_it(self):
        secret = "sk-" + "a3" * 25
        path = self.stage("plan.txt", secret.encode("utf-16"))
        path.write_text("safe", encoding="utf-8")
        with self.assertRaises(ValueError) as error:
            privacy.scan_index(staged=True)
        self.assertIn("plan.txt", str(error.exception))
        self.assertNotIn(secret, str(error.exception))

    def test_unstaged_files_and_historical_notes_are_not_exported(self):
        self.stage(".gitattributes", b"docs/audits export-ignore\nAGENTS.md export-ignore\n")
        self.stage("docs/audits/history.md", b"internal")
        self.stage("AGENTS.md", b"internal")
        self.stage("apps/desktop/package.json", b'{"version":"1.2.3"}')
        for name in ["LICENSE", "THIRD_PARTY_NOTICES.md", "manage.py", "packages/engine/requirements.txt",
                     "packages/workspace/public/logos/LICENSE.lobe-icons.txt",
                     "packages/workspace/src/components/ui/orb/LICENSE"]:
            self.stage(name, b"source")
        target = self.stage("notes.txt", b"staged")
        snapshot = privacy.scan_index()
        self.stage("notes.txt", b"later")
        target.write_text("private")
        (self.root / ".env").write_text("private")
        archive = privacy.export_source(snapshot)
        with ZipFile(archive) as package:
            self.assertEqual(package.read("ai-group-1.2.3/notes.txt"), b"staged")
            self.assertFalse(any(name.endswith((".env", "AGENTS.md", "history.md")) for name in package.namelist()))
        self.assertTrue(archive.with_suffix(".zip.sha256").read_text().startswith(sha256(archive.read_bytes()).hexdigest()))


class NoticeTests(unittest.TestCase):
    def make_package(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name in notices.DOCUMENTS:
            (root / name).write_bytes((notices.ROOT / name).read_bytes())
        folder = root / "licenses"
        folder.mkdir()
        runtime = root / "_internal/pypdfium2_raw"
        runtime.mkdir(parents=True)
        (runtime / "pdfium.dll").touch()
        index = {}
        content = bytearray()
        for name in sorted(notices.REQUIRED):
            names = ["LICENSE"] if name != "pypdfium2" else [
                "pdf/LICENSES/BSD-3-Clause.txt", "pdf/BUILD_LICENSES/pdfium.txt", "pdf/BUILD_LICENSES/freetype.txt"]
            block = "".join(f"--- {path} ---\ntext\n" for path in names).encode()
            index[name] = dict(files=names, source="https://example.invalid/", bytes=len(block),
                               sha256=sha256(block).hexdigest())
            content.extend(block)
        (folder / "manifest.json").write_text(json.dumps(index))
        (folder / "python.txt").write_bytes(content)
        return root

    def test_changed_or_missing_notice_fails_verification(self):
        root = self.make_package()
        notices.verify_notices(root)
        (root / "licenses/python.txt").write_bytes(b"incomplete")
        with self.assertRaisesRegex(ValueError, "Incomplete notices"):
            notices.verify_notices(root)

    def test_old_pdf_binary_fails_verification(self):
        root = self.make_package()
        (root / "_internal/mupdfcpp64.dll").touch()
        with self.assertRaisesRegex(ValueError, "legacy PDF"):
            notices.verify_notices(root)

    def test_pdfium_third_party_notices_cannot_be_omitted(self):
        root = self.make_package()
        path = root / "licenses/manifest.json"
        index = json.loads(path.read_bytes())
        index["pypdfium2"]["files"].pop()
        path.write_text(json.dumps(index))
        with self.assertRaisesRegex(ValueError, "freetype"):
            notices.verify_notices(root)
