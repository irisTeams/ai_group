"""Immutable per-run connection settings; credentials never enter the run JSON."""
from dataclasses import dataclass, field
from hashlib import sha256
from urllib.parse import urlsplit

from app.services.discussion.context import effective_window


def endpoint_audit(value: str) -> dict:
    # Legacy endpoints may contain credentials. Persist neither userinfo nor path/query.
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        origin = f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "")
    except ValueError:
        origin = "invalid"
    return {"origin": origin, "endpoint_hash": sha256(value.encode()).hexdigest()}


@dataclass(frozen=True)
class ProviderSnapshot:
    id: str
    name: str
    api_base: str = field(repr=False)


@dataclass(frozen=True)
class ModelSnapshot:
    id: str
    name: str
    model_name: str
    context_window: int
    modality: str
    enabled: bool
    is_chief_judge: bool
    provider: ProviderSnapshot | None
    api_base: str = field(repr=False)
    api_key: str = field(repr=False)
    accepts_image: bool = False

    @classmethod
    def capture(cls, model):
        provider = model.provider
        return cls(model.id, model.name, model.model_name,
                   effective_window(model.model_name, model.context_window, provider.name if provider else ""),
                   model.modality or "text", bool(model.enabled), bool(model.is_chief_judge),
                   ProviderSnapshot(provider.id, provider.name, provider.api_base or "") if provider else None,
                   model.api_base or (provider.api_base if provider else "") or "", model.api_key or "",
                   bool(getattr(model, "accepts_image", False)))

    def audit(self):
        return {"id": self.id, "name": self.name, "model_name": self.model_name,
                "context_window": self.context_window, "modality": self.modality,
                "accepts_image": self.accepts_image,
                "provider_id": self.provider.id if self.provider else None,
                "provider_name": self.provider.name if self.provider else "",
                **endpoint_audit(self.api_base)}


@dataclass(frozen=True)
class SearchSnapshot:
    max_queries_per_model: int
    channels: tuple = field(repr=False)

    @classmethod
    def capture(cls, config):
        return cls(config.max_queries_per_model, tuple(config.channels))

    def audit(self):
        return {"max_queries_per_model": self.max_queries_per_model,
                "max_results": self.channels[0].max_results, "timeout_seconds": self.channels[0].timeout_seconds,
                "deepseek_enabled": any(c.provider == "deepseek" for c in self.channels)}


@dataclass(frozen=True)
class RuntimeConfig:
    models: tuple[ModelSnapshot, ...]
    search: SearchSnapshot | None
    chief_id: str

    @classmethod
    def capture(cls, models, search=None, chief_id=None):
        captured = tuple(ModelSnapshot.capture(model) for model in models)
        if not captured:
            raise ValueError("No model configuration to capture")
        if chief_id not in {model.id for model in captured}:
            chief_id = next((model.id for model in captured if model.is_chief_judge), captured[0].id)
        return cls(captured, SearchSnapshot.capture(search) if search else None, chief_id)

    def model(self, model_id):
        return next((model for model in self.models if model.id == model_id), None)

    def audit(self):
        return {"models": [model.audit() for model in self.models],
                "search": self.search.audit() if self.search else None, "chief_id": self.chief_id}
