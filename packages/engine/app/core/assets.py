"""Check the small, fixed set of assets required before the first screen."""
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


class _EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls: set[str] = set()
        self.has_entry = False

    def handle_starttag(self, tag, attributes):
        values = dict(attributes)
        if tag == "script":
            url = values.get("src")
            if values.get("type") == "module" and url:
                self.has_entry = True
        elif tag == "link" and values.get("rel") in {"stylesheet", "modulepreload"}:
            url = values.get("href")
        else:
            return
        if url:
            self.urls.add(url)


def workspace_available(directory: Path) -> bool:
    """Reject incomplete packages without recursively scanning large installations."""
    try:
        directory = directory.resolve(strict=True)
        index = (directory / "index.html").resolve(strict=True)
        if not index.is_relative_to(directory):
            return False
        parser = _EntryAssets()
        parser.feed(index.read_text(encoding="utf-8"))
        parser.close()
        if not parser.has_entry:
            return False
        for url in parser.urls:
            parts = urlsplit(url)
            if parts.scheme or parts.netloc or not parts.path:
                return False
            path = (directory / unquote(parts.path).lstrip("/")).resolve(strict=True)
            if not path.is_relative_to(directory) or not path.is_file() or path.stat().st_size == 0:
                return False
        return True
    except (OSError, ValueError, RuntimeError):
        return False
