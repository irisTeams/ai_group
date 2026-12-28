"""Search settings never expose provider URLs, vendor selection or credentials."""
from pydantic import BaseModel, ConfigDict, Field


# Only the fixed, anonymous pool and the official DeepSeek search tool may
# receive keywords. No endpoint or chat-model key comes from the request.
PUBLIC_ENDPOINTS = {
    "exa": "https://mcp.exa.ai/mcp",
    "parallel": "https://mcp.parallel.ai/mcp",
    "firecrawl": "https://api.firecrawl.dev/v2/search",
    "keenable": "https://api.keenable.ai/v1/search/public",
}
DEEPSEEK_BASE = "https://api.deepseek.com/v1"


class SearchSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    deepseek_enabled: bool
    api_key: str | None = Field(default=None, max_length=512, repr=False)
    clear_api_key: bool = False


class SearchSettingsPublic(BaseModel):
    ready: bool = True
    deepseek_enabled: bool
    has_api_key: bool


class SearchTestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    settings: SearchSettingsInput
    query: str = Field(default="DeepSeek", min_length=1, max_length=500)


class WebResult(BaseModel):
    title: str
    url: str
    excerpt: str
    published_at: str | None = None
