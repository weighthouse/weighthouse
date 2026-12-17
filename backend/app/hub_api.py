"""The Hub — provider-shaped read surfaces over the library.

Off by default (``HUB_ENABLED=false``): every route answers 404 with
no session, no key, nothing. Each enabled provider contributes one
downstream adapter (``providers/downstream_hf.py``,
``providers/downstream_ms.py``) that serves its own wire shape from the
same storage. Visibility, grants, atoms, and bytes are shared; the
adapter decides only the envelope and the paths.

See docs/hub.md for the contract.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter

from .providers import provider_spec
from .providers.downstream import HubApi

logger = logging.getLogger("hub")


def create_hub_router(
    *,
    database: Any,
    get_settings,
    auth_service: Any,
    sources: Any,
    indexer: Any,
    model_storage: Any,
    locations: list[Any],
) -> APIRouter:
    api = HubApi(
        database=database,
        get_settings=get_settings,
        auth_service=auth_service,
        indexer=indexer,
        model_storage=model_storage,
        locations=locations,
    )
    router = APIRouter()
    # Routes are always registered; dispatch 404s when the provider
    # surface is disabled, keeping the zero-surface guarantee without
    # conditional route tables.
    for provider in api.providers():
        spec = provider_spec(provider)
        if spec is None:
            logger.warning("hub: unknown provider %r in HUB_PROVIDERS; ignoring", provider)
            continue
        spec.downstream(router, api)
    return router
