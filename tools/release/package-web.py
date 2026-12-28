"""Build a portable Windows Web archive containing only the frozen runtime and UI."""
from hashlib import file_digest
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def package() -> None:
    root = Path(__file__).resolve().parents[2]
    desktop = root / "apps/desktop"
    version = json.loads((desktop / "package.json").read_text(encoding="utf-8"))["version"]
    release = root / "dist/windows"
    folder = release / "AI Group Web"
    for name in ("AI Group Web.exe", "_internal/frontend/index.html", "_internal/token-cache"):
        if not (folder / name).exists():
            raise FileNotFoundError(name)
    archive = release / f"AI-Group-Web-{version}-Windows-x64.zip"
    partial = archive.with_suffix(".zip.pending")
    with ZipFile(partial, "w", compression=ZIP_DEFLATED, compresslevel=6) as out:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                if not path.resolve().is_relative_to(folder.resolve()) or path.is_symlink():
                    raise ValueError("Unexpected external dependency")
                original = path.relative_to(release).as_posix()
                if any(part.startswith((".env", ".test-data")) or part in ("uploads", "workspace", "tests")
                       for part in path.relative_to(folder).parts) or path.suffix in (".db", ".sqlite", ".key"):
                    raise ValueError("Workspace data in web package")
                out.write(path, original)
    with ZipFile(partial) as check:
        if check.testzip() is not None:
            raise ValueError("Web archive integrity check failed")
    partial.replace(archive)
    with archive.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(f"Created {archive.name} ({archive.stat().st_size / 1048576:.1f} MiB)")


if __name__ == "__main__":
    package()
