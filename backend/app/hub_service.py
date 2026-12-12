"""The source seam: one class the rest of the app asks for upstreams.

``HubService`` builds one adapter per enabled source profile and
dispatches every upstream call by source id. Methods take an optional
``source``; absent it, the deployment's primary source is used — so a
single-source ModelScope deployment behaves exactly like a Hugging Face
one through the same entry points.
"""

from __future__ import annotations

from typing import Any

from .config import Settings
from .providers.huggingface import (
    GGUF_MAX_HEADER_BYTES,
    GGUF_MAX_RANGE_BYTES,
    GGUF_RANGE_PATTERN,
    HuggingFaceSource,
    parse_gguf_range,
    validate_gguf_filename,
)
from .providers.modelscope import ModelScopeSource
from .sources import SOURCE_HUGGINGFACE, SOURCE_MODELSCOPE, SourceRegistry, build_sources

__all__ = [
    "GGUF_MAX_HEADER_BYTES",
    "GGUF_MAX_RANGE_BYTES",
    "GGUF_RANGE_PATTERN",
    "HubService",
    "HuggingFaceSource",
    "ModelScopeSource",
    "parse_gguf_range",
    "validate_gguf_filename",
]


class HubService:
    def __init__(self, settings: Settings, sources: SourceRegistry | None = None):
        self.settings = settings
        self.sources = sources or build_sources(settings)
        self._adapters: dict[str, Any] = {}
        for profile in self.sources.enabled_sources():
            if profile.provider == SOURCE_HUGGINGFACE:
                self._adapters[profile.id] = HuggingFaceSource(settings, profile=profile)
            elif profile.provider == SOURCE_MODELSCOPE:
                self._adapters[profile.id] = ModelScopeSource(settings, profile)

    @property
    def primary_id(self) -> str:
        return self.sources.primary_id

    def adapter_for(self, source: str | None = None) -> Any:
        profile = self.sources.resolve(source)
        adapter = self._adapters.get(profile.id)
        if adapter is None:
            raise ValueError(f"Source {profile.id!r} is enabled but has no adapter.")
        return adapter

    @staticmethod
    def serialize_model(info: Any) -> dict[str, Any]:
        return HuggingFaceSource.serialize_model(info)

    def search_models(self, *args: Any, source: str | None = None, **kwargs: Any) -> list[dict[str, Any]]:
        return self.adapter_for(source).search_models(*args, **kwargs)

    def model_summary(self, repo_id: str, *args: Any, source: str | None = None, **kwargs: Any) -> dict[str, Any]:
        return self.adapter_for(source).model_summary(repo_id, *args, **kwargs)

    def model_details(self, repo_id: str, *args: Any, source: str | None = None, **kwargs: Any) -> dict[str, Any]:
        return self.adapter_for(source).model_details(repo_id, *args, **kwargs)

    def read_model_card(self, repo_id: str, *args: Any, source: str | None = None, **kwargs: Any) -> str | None:
        return self.adapter_for(source).read_model_card(repo_id, *args, **kwargs)

    def read_gguf_range(self, repo_id: str, *args: Any, source: str | None = None, **kwargs: Any) -> dict[str, Any]:
        return self.adapter_for(source).read_gguf_range(repo_id, *args, **kwargs)

    def close(self) -> None:
        for adapter in self._adapters.values():
            adapter.close()
