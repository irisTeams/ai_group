"""Collect notices for the files actually selected by PyInstaller, offline."""
from __future__ import annotations

import argparse
import ast
from hashlib import sha256
from importlib import metadata
import json
from pathlib import Path
import platform
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
DOCUMENTS = ("LICENSE", "THIRD_PARTY_NOTICES.md")
REQUIRED = {"python", "pyinstaller", "pypdfium2", "tiktoken", "openai", "fastapi", "certifi"}
NOTICE = re.compile(r"^(?:licen[cs]es?|copying|copyright|notice|patents|unlicense)(?:$|[._-])", re.I)


def normalized(name: str) -> str:
    return re.sub("[-_.]+", "-", name).lower()


def selected_distributions(toc: Path) -> list[metadata.Distribution]:
    """Match original source filenames to wheel RECORDs, including namespace packages."""
    analysis = ast.literal_eval(toc.read_text(encoding="utf-8"))
    inputs = set()
    for records in analysis:
        if not isinstance(records, list):
            continue
        for item in records:
            if not isinstance(item, tuple) or len(item) != 3 or not isinstance(item[1], str):
                continue
            path = Path(item[1])
            if "site-packages" in path.parts:
                inputs.add(path)
    found = {}
    for dist in metadata.distributions():
        root = Path(dist.locate_file(""))
        files = dist.files or ()
        if not any(root / file in inputs for file in files):
            continue
        name = normalized(dist.name)
        if name in {"pymupdf", "pymupdfb", "fitz"}:
            raise ValueError(f"Unexpected PDF dependency in build: {name}")
        found[name] = dist
        inputs.difference_update(root / file for file in files)
    if inputs:
        unknown = sorted({p.name for p in inputs})
        raise ValueError(f"Bundled files without Python distribution metadata: {unknown[:10]}")
    found["pyinstaller"] = metadata.distribution("pyinstaller")
    return [found[name] for name in sorted(found)]


def wheel_texts(dist: metadata.Distribution) -> dict[str, str]:
    texts = {}
    for entry in sorted(dist.files or (), key=str):
        # A .dist-info/licenses directory can also hold nested third-party licenses.
        nested = any(part.endswith(".dist-info") and entry.parts[i + 1] == "licenses"
                     for i, part in enumerate(entry.parts[:-1]))
        if not (nested or NOTICE.search(entry.name)) or entry.suffix in {".py", ".pyc", ".pyd"}:
            continue
        if entry.is_absolute() or ".." in entry.parts:
            raise ValueError(f"Invalid license path in {dist.name}")
        data = Path(dist.locate_file(entry)).read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            # FreeType's original license uses Latin-1.
            text = data.decode("latin-1")
        if not text.strip() or "\0" in text:
            raise ValueError(f"Invalid license text: {dist.name}/{entry.name}")
        texts[entry.as_posix()] = text
    if not texts:
        raise ValueError(f"Missing redistribution notices for {dist.name} {dist.version}")
    return texts


def collect(toc: Path, target: Path) -> None:
    if not (target / "_internal").is_dir():
        raise ValueError("Build the application first")
    folder = target / "licenses"
    folder.mkdir(exist_ok=True)
    for name in DOCUMENTS:
        (target / name).write_bytes((ROOT / name).read_bytes())

    manifest = {}
    notices = bytearray()

    def add(name: str, version: str, source: str, texts: dict[str, str]) -> None:
        offset = len(notices)
        notices.extend(f"==== {name} {version} ====\n{source}\n\n".encode())
        for relative, text in texts.items():
            notices.extend(f"--- {relative} ---\n{text}\n\n".encode())
        manifest[name] = dict(version=version, source=source, files=list(texts), bytes=len(notices) - offset,
                              sha256=sha256(notices[offset:]).hexdigest())

    version = platform.python_version()
    license_file = Path(sys.base_prefix) / "LICENSE.txt"
    if not license_file.is_file():
        raise ValueError("Use a CPython build with LICENSE.txt in its installation directory")
    add("python", version, f"https://www.python.org/ftp/python/{version}/Python-{version}.tar.xz",
        {"LICENSE.txt": license_file.read_text(encoding="utf-8")})
    for dist in selected_distributions(toc):
        name = normalized(dist.name)
        add(name, dist.version, f"https://pypi.org/project/{name}/{dist.version}/#files", wheel_texts(dist))

    (folder / "python.txt").write_bytes(notices)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    verify_notices(target)
    print(f"PASS  {len(manifest)} runtime components with source references and notices")


def verify_notices(target: Path) -> None:
    for name in DOCUMENTS:
        if (target / name).read_bytes() != (ROOT / name).read_bytes():
            raise ValueError(f"Missing or outdated {name}")
    folder = target / "licenses"
    entries = json.loads((folder / "manifest.json").read_bytes())
    missing = REQUIRED.difference(entries)
    if missing:
        raise ValueError(f"Required notices missing: {sorted(missing)}")
    text = (folder / "python.txt").read_bytes()
    offset = 0
    for name, entry in entries.items():
        end = offset + entry["bytes"]
        block = text[offset:end]
        if (not entry["files"] or not entry["source"].startswith("https://") or end <= offset
                or sha256(block).hexdigest() != entry["sha256"]
                or any(f"--- {path} ---\n".encode() not in block for path in entry["files"])):
            raise ValueError(f"Incomplete notices: {name}")
        offset = end
    if offset != len(text):
        raise ValueError("Invalid combined notices length")
    pdf = entries["pypdfium2"]["files"]
    for required in ("LICENSES/BSD-3-Clause.txt", "BUILD_LICENSES/pdfium.txt", "BUILD_LICENSES/freetype.txt"):
        if not any(path.endswith("/" + required) for path in pdf):
            raise ValueError(f"Missing PDF notice {required}")
    runtime = target / "_internal"
    if not (runtime / "pypdfium2_raw/pdfium.dll").is_file():
        raise ValueError("Missing PDFium runtime")
    if any("mupdf" in path.name.lower() for path in runtime.rglob("*")):
        raise ValueError("Unexpected legacy PDF runtime")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    collect(args.analysis, args.target)
