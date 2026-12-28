"""Local filters for the search planner and outgoing terms, independent of vendor."""
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote

from app.services.web_search.providers import public_source_url


_INVISIBLE = {ord(c): None for c in "\u200b\u200c\u200d\u2060\ufeff\u00ad"}
# Match actual values, not standalone topics such as "身份证换领" or "API key rotation".
# Bounded groups keep matching inexpensive even for pasted logs and documents.
_PRIVATE = re.compile(
    r"-----BEGIN [^\n-]{0,40}PRIVATE KEY-----[\s\S]*?(?:-----END [^\n-]{0,40}PRIVATE KEY-----|\Z)"
    r"|(?:api[ _-]?key|access[ _-]?token|client[ _-]?secret|password|passwd|"
    r"密码|密钥|口令|验证码|护照号|证件号|身份证号|银行卡号|手机号|电话号码|微信号)"
    r"""["']?\s{0,8}(?:[:=]|是|为)\s{0,8}["']?(?P<value>[^\s,。;；!?？"'<>]{4,512})"""
    r"|(?:sk[-_]|gh[pousr]_|github_pat_|AKIA|AIza|bearer\s{1,8})[a-z0-9_./+=-]{8,}"
    r"|[a-z0-9_.+%~-]{1,64}\s{0,4}@\s{0,4}[a-z0-9.-]{1,255}\.[a-z]{2,63}"
    r"|(?<!\d)(?:\+?86[ -]?)?1[3-9](?:[ -]?\d){9}(?!\d)"
    r"|(?<!\d)\d{6}[ -]?\d{8}[ -]?\d{3}[\dx](?!\d)"
    r"|(?<!\d)\d(?:[ -]?\d){14,18}(?!\d)"
    r"|(?<!\d)\+\d(?:[ ()-]{0,3}\d){8,14}(?!\d)"
    r"|(?<!\d)\(?\d{3,4}\)?[ -]\d{3,4}[ -]\d{4}(?!\d)"
    r"|(?<!\d)0\d{2,3}-\d{7,8}(?!\d)",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s，。；,'\"<>]+", re.IGNORECASE)
_PRIVATE_HOST = re.compile(
    r"(?<![a-z0-9_.])(?:localhost:\d+|(?:(?:10|127)\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))"
    r"(?:\.\d{1,3}){2}(?!\d)(?::\d{1,5})?)(?:/[^\s，。；,'\"<>]*)?", re.IGNORECASE,
)


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_INVISIBLE)


def normalized_term(value: str) -> str:
    """Same term with width, invisible separators or case changed counts once."""
    return " ".join(_normalize(value).casefold().split())


def _compact(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _private_url(value: str) -> bool:
    return not public_source_url(value) or "?" in value or "#" in value


@dataclass(frozen=True, repr=False)
class SearchPrivacy:
    question: str = ""
    protected: frozenset[str] = frozenset()

    @classmethod
    def prepare(cls, question: str) -> "SearchPrivacy":
        """Mask before asking the planner. The original question is used for the answer."""
        protected = set()

        def mask(match):
            value = match.groupdict().get("value") or match.group()
            compact = _compact(value)
            if len(compact) >= 6:
                protected.add(compact)
            return " [已隐去] "

        text = _normalize(unquote(question))
        text = _URL.sub(lambda m: mask(m) if _private_url(m.group()) else m.group(), text)
        text = _PRIVATE_HOST.sub(mask, text)
        text = _PRIVATE.sub(mask, text)
        return cls(text if "[已隐去]" in text else question, frozenset(protected))

    def accepts(self, query: str) -> bool:
        """Do not persist or dispatch sensitive generated terms, even after reformatting."""
        if re.search(r"[\ud800-\udfff\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", query):
            return False
        text = _normalize(unquote(query))
        if "[已隐去]" in text or _PRIVATE.search(text) or _PRIVATE_HOST.search(text):
            return False
        if any(_private_url(match.group()) for match in _URL.finditer(text)):
            return False
        compact = _compact(text)
        return not any(value in compact for value in self.protected)
