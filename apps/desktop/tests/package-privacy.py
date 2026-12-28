"""Fail on private workspace files or common credential patterns in ship sources."""
from pathlib import Path
import re
import sys
import zipfile

root = Path(__file__).resolve().parents[3]
archive = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else root / "build/payload.zip"
with zipfile.ZipFile(archive) as payload:
    names = payload.namelist()
    forbidden = [name for name in names if re.search(
        r"(^|/)(?:\.env(?:\..*)?|workspace\.db(?:-.*)?|\.test-data|uploads|tests|id_rsa|id_ed25519)(/|$)|\.(?:db|sqlite|sqlite3|pem|key)$",
        name, re.I) and name != "resources/backend/_internal/certifi/cacert.pem"]
    assert b"PRIVATE KEY" not in payload.read("resources/backend/_internal/certifi/cacert.pem")
    assert not forbidden, "Private file names in payload: " + str(forbidden)
    assert any(name.endswith("backend/ai-group-api.exe") for name in names)
    assert any(name.endswith("resources/app.asar") for name in names)
    print(f"PASS: {len(names)} payload entries; no environment files, databases, uploads, test data or private key files")

sys.path.insert(0, str(root))
from tools.sources import source_files

patterns = {
    "credential": re.compile(rb"(?:sk-[a-zA-Z0-9_-]{28,}|ghp_[a-zA-Z0-9]{25,}|github_pat_[a-zA-Z0-9_]{30,}|-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----)"),
    "local-user-path": re.compile(re.escape(str(Path.home()).encode()), re.I),
}
hits = []
for file in source_files():
    name = file.relative_to(root).as_posix()
    if not file.is_file() or file.suffix.lower() not in (".py", ".cjs", ".ts", ".vue", ".json", ".md", ".html", ".ps1", ".cs", ".xaml"):
        continue
    for category, pattern in patterns.items():
        if pattern.search(file.read_bytes()):
            hits.append((name, category))
assert not hits, "Review candidate source files (values redacted): " + str(hits)
print("PASS: publishable source scan; no matching credentials or local user paths")
