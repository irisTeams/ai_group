"""Model connection requests and saved configuration responses."""
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional
from datetime import datetime


class ProviderCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    icon: str = "model"
    color: str = "#10A37F"
    api_base: str = Field(default="", max_length=512)
    description: str = ""
    sort_order: int = 0


class ProviderResponse(BaseModel):
    id: str
    name: str
    icon: str
    color: str
    api_base: str
    description: str
    sort_order: int
    created_at: datetime
    updated_at: datetime


class ModelConfigCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    icon: str = "model"
    color: str = "#10A37F"
    description: str = ""
    provider_id: str = Field(min_length=1, max_length=36)
    model_name: str = Field(min_length=1, max_length=200)
    api_base: str = Field(default="", max_length=512)
    api_key: str = Field(default="", max_length=512, repr=False)
    enabled: bool = True
    accepts_image: bool = False
    context_window: Optional[int] = Field(default=None, ge=1024, le=10000000, strict=True)
    sort_order: int = 0


class ModelConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    icon: Optional[str] = None
    color: Optional[str] = None
    description: Optional[str] = None
    provider_id: Optional[str] = Field(default=None, min_length=1, max_length=36)
    model_name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    api_base: Optional[str] = Field(default=None, max_length=512)
    api_key: Optional[str] = Field(default=None, max_length=512, repr=False)
    enabled: Optional[bool] = None
    accepts_image: Optional[bool] = None
    context_window: Optional[int] = Field(default=None, ge=1024, le=10000000, strict=True)
    sort_order: Optional[int] = None


class ModelConfigResponse(BaseModel):
    id: str
    name: str
    icon: str
    color: str
    description: str
    provider_id: str
    model_name: str
    api_base: str
    is_chief_judge: bool
    enabled: bool
    accepts_image: bool = False
    context_window: int
    sort_order: int
    created_at: datetime
    updated_at: datetime


class ChiefJudgeSetRequest(BaseModel):
    model_id: str


class ModelCatalogRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    api_base: str = Field(min_length=1, max_length=512)
    api_key: str = Field(default="", max_length=512, repr=False)


class ModelConnectionCreate(ModelCatalogRequest):
    provider_id: Optional[str] = Field(default=None, max_length=36)
    provider_name: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    model_name: str = Field(min_length=1, max_length=200)
    context_window: Optional[int] = Field(default=None, ge=1024, le=10000000)
    accepts_image: bool = False


class ConnectionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    model_name: str = Field(min_length=1, max_length=200)
    context_window: Optional[int] = Field(default=None, ge=1024, le=10000000)
    accepts_image: bool = False


class ModelConnectionsCreate(ModelCatalogRequest):
    provider_id: Optional[str] = Field(default=None, max_length=36)
    provider_name: str = Field(min_length=1, max_length=100)
    models: list[ConnectionModel] = Field(min_length=1, max_length=50)


class EmbeddingConfigCreate(BaseModel):
    name: str
    icon: str = "database"
    color: str = "#6C5CE7"
    description: str = ""
    provider: str = "openai"
    model_name: str = "text-embedding-3-small"
    api_base: str = ""
    api_key: str = Field(default="", repr=False)
    dimension: int = 1536
    enabled: bool = True
    sort_order: int = 0


class EmbeddingConfigUpdate(BaseModel):
    name: Optional[str] = None
    icon: Optional[str] = None
    color: Optional[str] = None
    description: Optional[str] = None
    provider: Optional[str] = None
    model_name: Optional[str] = None
    api_base: Optional[str] = None
    api_key: Optional[str] = Field(default=None, repr=False)
    dimension: Optional[int] = None
    enabled: Optional[bool] = None
    sort_order: Optional[int] = None


class RerankConfigCreate(BaseModel):
    name: str
    icon: str = "rank"
    color: str = "#0984E3"
    description: str = ""
    provider: str = "openai"
    model_name: str = ""
    api_base: str = ""
    api_key: str = Field(default="", repr=False)
    enabled: bool = True
    sort_order: int = 0


class RerankConfigUpdate(BaseModel):
    name: Optional[str] = None
    icon: Optional[str] = None
    color: Optional[str] = None
    description: Optional[str] = None
    provider: Optional[str] = None
    model_name: Optional[str] = None
    api_base: Optional[str] = None
    api_key: Optional[str] = Field(default=None, repr=False)
    enabled: Optional[bool] = None
    sort_order: Optional[int] = None
