"""Check Git blobs and create a source-only archive from an immutable index tree."""
from __future__ import annotations

import argparse
from hashlib import file_digest
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_NAME = re.compile(
    r"(^|/)(?:\.env(?:\..*)?|\.envrc|\.npmrc|\.pypirc|[._]netrc|\.secrets(?:\..*)?|\.aws|\.ssh|"
    r"\.git|\.test-data|uploads|logs|backups|id_(?:rsa|ecdsa|ed25519|dsa)|"
    r"(?:credentials|service[-_]account[^/]*|client_secret[^/]*|[^/]+-firebase-adminsdk-[^/]*)\.json)(/|$)"
    r"|\.(?:db|sqlite3?)(?:-.*|\.bak)?$|\.(?:key|pem|ppk|pfx|p12|jks|keystore|ovpn|har|dmp|log|sql\.gz|sql\.bak)$", re.I)
PATTERNS = {
    "private key": re.compile(rb"-----BEGIN (?:RSA |OPENSSH |ENCRYPTED |EC |DSA )?PRIVATE KEY-----"),
    "access token": re.compile(rb"(?<![A-Za-z0-9])(?:sk-[\w-]{24,}|gh[pousr]_[\w]{25,}|github_pat_[\w]{30,}|"
                               rb"AKIA[A-Z0-9]{16}|AIza[\w-]{35}|xox[baprs]-[\w-]{20,}|hf_[A-Za-z0-9]{30,})"),
    "credential assignment": re.compile(
        rb"""(?i)(?:api[_-]?key|access[_-]?token|client[_-]?secret|db_password|secret_key)["']?\s*[:=]\s*["']"""
        rb"""(?=[^"'\s]{24,}["'])(?=[^"'\s]*\d)(?=[^"'\s]*[A-Z])[a-z0-9+/_.=-]+["']"""),
    "local user path": re.compile(rb"(?i)(?:[a-z]:[\\/]+users[\\/]+(?!public[\\/]|default[\\/])|/users/|/home/)"
                                  rb"[a-z0-9_.-]{2,}[\\/]+"),
    "credentials in URL": re.compile(rb"(?i)\b(?:https?|mysql(?:\+\w+)?|postgres(?:ql)?|redis)://"
                                      rb"[\w.-]+:[^\s@/<>]{14,}@[a-z0-9.-]+"),
}


def private_path(name: str) -> bool:
    path = PurePosixPath(name)
    if path.name == ".env.example":
        name = path.parent.as_posix()
    return bool(PRIVATE_NAME.search(name))


def findings(name: str, content: bytes) -> list[str]:
    if private_path(name):
        return ["private file"]
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        content = content.decode("utf-16", errors="replace").encode()
    return [label for label, pattern in PATTERNS.items() if pattern.search(content)]


def git(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, input=data, stdout=subprocess.PIPE, check=True).stdout


def scan_index(staged: bool = False) -> str:
    tree = git("write-tree").decode().strip()
    changed = None
    if staged:
        changed = set(git("diff", "--cached", "--name-only", "--no-renames", "--diff-filter=ACMRT",
                          "-z").decode().split("\0"))
    blobs = []
    for entry in git("ls-tree", "-rz", tree).decode().split("\0"):
        if not entry:
            continue
        info, name = entry.split("\t", 1)
        if changed is not None and name not in changed:
            continue
        mode, kind, oid = info.split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"Review external file reference: {name!r}")
        blobs.append((oid, name))

    problems = []
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        for oid, name in blobs:
            proc.stdin.write(f"{oid}\n".encode())
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) != 3 or header[0].decode() != oid or header[1] != b"blob":
                raise ValueError("Git did not return the requested blob")
            size = int(header[2])
            content = proc.stdout.read(size)
            if len(content) != size or proc.stdout.read(1) != b"\n":
                raise ValueError("Truncated Git blob")
            for label in findings(name, content):
                problems.append(f"{name!r} ({label})")
        proc.stdin.close()
        if proc.wait():
            raise ValueError("git cat-file failed")
    if problems:
        raise ValueError("Review these staged files. Values are hidden.\n" + "\n".join(problems))
    print(f"PASS  {len(blobs)} Git files checked")
    return tree


def export_source(tree: str) -> Path:
    version = json.loads(git("show", f"{tree}:apps/desktop/package.json"))["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Invalid source version")
    folder = ROOT / "dist/source"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"AI-Group-{version}-source.zip"
    tmp = dest.with_suffix(".zip.pending")
    prefix = f"ai-group-{version}/"
    git("archive", "--format=zip", f"--prefix={prefix}", f"--output={tmp}", tree)
    with ZipFile(tmp) as archive:
        names = set()
        for item in archive.infolist():
            if item.is_dir():
                continue
            path = item.filename.removeprefix(prefix)
            if (not item.filename.startswith(prefix) or path.startswith(("docs/audits/", "dist/", "build/"))
                    or path == "AGENTS.md" or private_path(path) or ".." in path.split("/") or path in names):
                raise ValueError(f"Unexpected source entry: {path!r}")
            names.add(path)
        required = {"LICENSE", "THIRD_PARTY_NOTICES.md", "manage.py", "packages/engine/requirements.txt",
                    "packages/workspace/public/logos/LICENSE.lobe-icons.txt", "packages/workspace/src/components/ui/orb/LICENSE"}
        if not required.issubset(names) or archive.testzip():
            raise ValueError("Source archive is incomplete")
    tmp.replace(dest)
    with dest.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    dest.with_suffix(".zip.sha256").write_text(f"{digest}  {dest.name}\n", encoding="ascii")
    print(f"PASS  {dest.relative_to(ROOT)}  {len(names)} files")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--source", action="store_true")
    args = parser.parse_args()
    try:
        snapshot = scan_index(args.staged)
        if args.source:
            export_source(snapshot)
    except (ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
