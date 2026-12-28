"""Resolve deployment-specific context windows and estimate local text tokens."""
import base64
import hashlib
import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from threading import Lock

logger = logging.getLogger(__name__)


MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    "gpt-5.5": 1_048_576,
    "gpt-5.5-free": 1_048_576,
    "gpt-5.4": 1_048_576,
    "gpt-5.4-mini": 131_072,
    "gpt-5.4-nano": 32_768,
    "claude-opus-4-8": 200_000,
    "claude-opus-4-8-think": 200_000,
    "claude-opus-4-7": 200_000,
    "claude-opus-4-7-think": 200_000,
    "claude-haiku-4-5": 200_000,
    "gemini-3.1-pro-preview": 1_048_576,
    "deepseek-v4-flash": 1_048_576,
    "deepseek-v4-pro": 1_048_576,
    "qwen3.7-plus": 1_000_000,
    "qwen3.7-max": 1_000_000,
    "qwen3.7-max-2026-05-17": 1_000_000,
}


MIN_WINDOW = 1_024
MAX_WINDOW = 10_000_000
DEFAULT_WINDOW = 32_768


def get_context_window(model_name: str, fallback: int = DEFAULT_WINDOW) -> int:
    """Fallback only. A saved deployment limit always takes precedence over a name."""
    name = (model_name or "").strip().casefold().rsplit("/", 1)[-1]
    return MODEL_CONTEXT_WINDOWS.get(name, fallback)


def effective_window(model_name: str, configured: int | None, provider: str = "") -> int:
    """Resolve the window once when a model is added or a run is snapshotted."""
    if type(configured) is int and configured > 0:
        return min(MAX_WINDOW, configured)
    # Local deployments may use a smaller runtime context than the base model.
    if "ollama" in provider.casefold():
        return 8_192
    return get_context_window(model_name)


def catalog_window(item: dict) -> int | None:
    """Only accept plausible input/total limits. Output caps are a different quantity."""
    limits = []
    for source in (item, item.get("top_provider"), item.get("limits")):
        if not isinstance(source, dict):
            continue
        for key in ("context_window", "context_length", "max_context_length",
                    "max_position_embeddings", "max_input_tokens", "input_token_limit"):
            value = source.get(key)
            if isinstance(value, str) and len(value) <= 10 and value.strip().isascii() and value.strip().isdigit():
                value = int(value)
            if type(value) is int and MIN_WINDOW <= value <= MAX_WINDOW:
                limits.append(value)
    return min(limits, default=None)


# The desktop build pre-populates tiktoken's standard cache. Construct an
# ordinary-text encoder using *only* the verified local asset. The public
# get_encoding() loader can perform an HTTP request on a cache miss or mismatch.
# Cache key, digest and cl100k_base split pattern follow tiktoken_ext.openai_public.
_CL100K_FILE = "9b5ad71b2ce5302211f9c61530b329a4922fc6a4"
_CL100K_DIGEST = "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"
_CL100K_PATTERN = (
    r"'(?i:[sdmt]|ll|ve|re)|[^\r\n\p{L}\p{N}]?+\p{L}++|\p{N}{1,3}+|"
    r" ?[^\s\p{L}\p{N}]++[\r\n]*+|\s++$|\s*[\r\n]|\s+(?!\S)|\s"
)
_ENCODER_LOCK = Lock()


@lru_cache(maxsize=1)
def _local_encoder():
    """Cache failure as well as success so an offline host never retries per fragment."""
    try:
        import tiktoken
        folder = os.environ.get("TIKTOKEN_CACHE_DIR", os.environ.get("DATA_GYM_CACHE_DIR"))
        if folder == "":
            return None
        directory = Path(folder) if folder else Path(tempfile.gettempdir()) / "data-gym-cache"
        with (directory / _CL100K_FILE).open("rb") as source:
            contents = source.read(2 * 1024 * 1024)
        if hashlib.sha256(contents).hexdigest() != _CL100K_DIGEST:
            logger.warning("本地分词表校验失败，改用 UTF-8 字节估算。")
            return None
        ranks = {base64.b64decode(token): int(rank) for token, rank in
                 (line.split() for line in contents.splitlines() if line)}
        return tiktoken.Encoding(name="ai_group_cl100k_ordinary", pat_str=_CL100K_PATTERN,
                                 mergeable_ranks=ranks, special_tokens={})
    except Exception as error:
        logger.debug("本地分词表不可用，改用 UTF-8 字节估算。%s", type(error).__name__)
        return None


def local_encoder():
    # lru_cache alone may execute the same cold constructor concurrently.
    with _ENCODER_LOCK:
        return _local_encoder()


def count_uncached_tokens(text: str) -> int:
    """Use exact whole-string boundaries for document slices, without keeping raw excerpts."""
    encoder = local_encoder()
    if encoder is not None:
        return len(encoder.encode_ordinary(text))
    return len(text.encode("utf-8", errors="replace"))


_count_tokens_piece = lru_cache(maxsize=512)(count_uncached_tokens)


def count_tokens(text: str) -> int:
    # Bound tokenizer work and cache retention for multi-megabyte documents.
    # Chunk boundaries may slightly overestimate, which is safe for input fitting.
    return sum(_count_tokens_piece(text[start:start + 8192]) for start in range(0, len(text), 8192))
