"""The provider registry — every provider the app supports, one entry each.

First-class means existing in both directions. This module is the single
place that names the providers; everything else builds from it. Adding a
provider is one entry here plus its upstream module and downstream adapter
— no call site anywhere may name a provider inline.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any

SOURCE_HUGGINGFACE = "huggingface"
SOURCE_MODELSCOPE = "modelscope"


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    display_name: str
    default_endpoint: str | None
    token_env: str
    upstream: Any  # (settings, profile) -> upstream client; imported lazily
    downstream: Any  # (router, api) -> None; imported lazily
    aliases: tuple[str, ...] = ()  # accepted in HUB_PROVIDERS


def _upstream(path: str, name: str, *, keyword: bool):
    def build(settings: Any, profile: Any):
        cls = getattr(importlib.import_module(path), name)
        return cls(settings, profile=profile) if keyword else cls(settings, profile)

    return build


def _downstream(path: str):
    def register(router: Any, api: Any) -> None:
        importlib.import_module(path).register(router, api)

    return register


PROVIDERS: dict[str, ProviderSpec] = {
    SOURCE_HUGGINGFACE: ProviderSpec(
        id=SOURCE_HUGGINGFACE,
        display_name="Hugging Face",
        default_endpoint="https://huggingface.co",
        token_env="HF_TOKEN",
        upstream=_upstream("app.providers.huggingface", "HuggingFaceSource", keyword=True),
        downstream=_downstream("app.providers.downstream_hf"),
        aliases=("hf",),
    ),
    SOURCE_MODELSCOPE: ProviderSpec(
        id=SOURCE_MODELSCOPE,
        display_name="ModelScope",
        default_endpoint=None,
        token_env="MODELSCOPE_API_TOKEN",
        upstream=_upstream("app.providers.modelscope", "ModelScopeSource", keyword=False),
        downstream=_downstream("app.providers.downstream_ms"),
    ),
}

KNOWN_PROVIDERS = tuple(PROVIDERS)

_ALIASES = {alias: spec.id for spec in PROVIDERS.values() for alias in spec.aliases}


def provider_spec(name: str) -> ProviderSpec | None:
    """Look up a provider by canonical id or alias (never raises)."""
    return PROVIDERS.get(name) or PROVIDERS.get(_ALIASES.get(name, ""))
