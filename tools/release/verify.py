"""Verify local Windows artifacts against their build inputs without extracting them."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

if __package__:
    from .notices import verify_notices
else:
    from notices import verify_notices

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packages/engine"))
from app.core.assets import workspace_available
from tools.privacy import private_path

BUILD = ROOT / "build"
RELEASE = ROOT / "dist/windows"
WORKSPACE = ROOT / "packages/workspace/dist"
VERSION = json.loads((ROOT / "apps/desktop/package.json").read_text(encoding="utf-8"))["version"]
PRIVATE = re.compile(
    r"(^|/)(?:\.env(?:\..*)?|\.test-data|workspace|uploads|tests|id_rsa|id_ed25519)(/|$)"
    r"|\.(?:db|sqlite3?)(?:-.*)?$|\.(?:key|pem|p12|pfx|log)$", re.I)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest(folder: Path) -> dict[str, str]:
    files = {}
    base = folder.resolve(strict=True)
    for path in folder.rglob("*"):
        require(path.resolve().is_relative_to(base) and not path.is_symlink(), f"External file in {folder.name}")
        if path.is_file():
            files[path.relative_to(folder).as_posix()] = digest(path)
    require(bool(files), f"Empty package: {folder.name}")
    return files


def verify_tree(archive: Path, folder: Path, prefix: str = "") -> dict[str, str]:
    files = manifest(folder)
    remaining = set(files)
    with ZipFile(archive) as package:
        for item in package.infolist():
            name = item.filename.replace("\\", "/")
            require(name.startswith(prefix) and ".." not in name.split("/"), "Invalid archive path")
            if item.is_dir():
                continue
            relative = name[len(prefix):]
            require(relative in remaining, f"Unexpected or duplicate file: {name}")
            remaining.remove(relative)
            if relative in {"resources/backend/_internal/certifi/cacert.pem", "_internal/certifi/cacert.pem"}:
                require(b"PRIVATE KEY" not in package.read(item), "Unexpected private key")
            else:
                require(not PRIVATE.search(relative) and not private_path(relative), f"Private data in package: {name}")
            require(item.file_size == (folder / relative).stat().st_size, f"Size mismatch: {name}")
            with package.open(item) as handle:
                require(hashlib.file_digest(handle, "sha256").hexdigest() == files[relative],
                        f"Archive contents differ: {name}")
    require(not remaining, f"{len(remaining)} files missing from {archive.name}")
    print(f"PASS  {archive.name}  {len(files)} files")
    return files


def checksum(path: Path, sums: Path) -> None:
    values = {name: value for value, name in (row.split("  ", 1) for row in sums.read_text().splitlines() if row)}
    require(values.get(path.name, "").lower() == digest(path), f"Invalid checksum: {path.name}")
    print(f"PASS  {path.name}  sha256 {values[path.name]}")


def verify(scope: str):
    require(workspace_available(WORKSPACE), "Incomplete workspace build")
    ui = manifest(WORKSPACE)
    for notice in ("licenses/dependencies.txt", "licenses/orb.txt", "licenses/geist.txt",
                   "licenses/noto-sans-sc.txt", "logos/LICENSE.lobe-icons.txt"):
        require(notice in ui and (WORKSPACE / notice).stat().st_size > 0, f"Missing UI notice: {notice}")
    if scope in {"desktop", "all"}:
        app = RELEASE / "win-unpacked"
        verify_notices(app / "resources/backend")
        for notice in ("LICENSE.electron.txt", "LICENSES.chromium.html"):
            require((app / notice).stat().st_size > 0, f"Missing Electron notice: {notice}")
        checksum(RELEASE / f"AI-Group-{VERSION}-Windows-x64-Setup.exe", RELEASE / "SHA256SUMS.txt")
        payload = BUILD / "payload.zip"
        require(digest(payload) == (BUILD / "payload.sha256").read_text().strip().lower(), "Invalid payload checksum")
        files = verify_tree(payload, app)
        indexed = {}
        for row in (BUILD / "payload.index").read_text(encoding="utf-8-sig").splitlines():
            value, size, relative = row.split("\t", 2)
            key = relative.replace("\\", "/")
            require(key in files and key not in indexed, f"Invalid installation file entry: {key}")
            require(int(size) == (app / key).stat().st_size, f"Invalid size: {key}")
            indexed[key] = value.lower()
        require(indexed == files, "Installer file manifest mismatch")
        require(ui == manifest(app / "resources/frontend"), "Desktop uses a different UI build")
    if scope in {"web", "all"}:
        archive = RELEASE / f"AI-Group-Web-{VERSION}-Windows-x64.zip"
        web = RELEASE / "AI Group Web"
        verify_notices(web)
        checksum(archive, archive.with_suffix(".zip.sha256"))
        verify_tree(archive, web, "AI Group Web/")
        require(ui == manifest(web / "_internal/frontend"), "Web uses a different UI build")
    print(f"PASS  {len(ui)} shared workspace files match the source build")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", choices=("web", "desktop", "all"), nargs="?", default="all")
    verify(parser.parse_args().scope)
