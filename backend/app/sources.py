"""Source registry: which upstream repositories this deployment serves.

A source is a provider profile — endpoint, token environment variable,
capabilities — built once at import from deployment config. Hugging Face is
the built-in primary when enabled; ModelScope is opt-in. ``SOURCES_JSON``
replaces the built-in profiles entirely for deployments that want full
control (custom endpoints, additional mirrors).

Secrets never appear in SOURCES_JSON: entries reference environment
variables by name. Configuration errors are fatal at boot with a precise
message — a half-configured registry must never reach the request path.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

SOURCE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
ENV_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

from .providers import (
    KNOWN_PROVIDERS,
    PROVIDERS,
    SOURCE_HUGGINGFACE,
    SOURCE_MODELSCOPE,
)

SOURCE_USER_UPLOAD = "user-upload"

_PROVIDER_DEFAULTS = {
    pid: {
        "display_name": spec.display_name,
        "endpoint": spec.default_endpoint,
        "token_env": spec.token_env,
    }
    for pid, spec in PROVIDERS.items()
}


@dataclass(frozen=True)
class SourceCapabilities:
    trending_sort: bool
    num_parameters_filter: bool
    apps_filter: bool
    native_param_counts: bool
    security_status: bool
    downloads_all_time: bool
    default_revision: str


_PROVIDER_CAPABILITIES = {
    SOURCE_HUGGINGFACE: SourceCapabilities(
        trending_sort=True,
        num_parameters_filter=True,
        apps_filter=True,
        native_param_counts=False,
        security_status=True,
        downloads_all_time=True,
        default_revision="main",
    ),
    SOURCE_MODELSCOPE: SourceCapabilities(
        trending_sort=False,
        num_parameters_filter=False,
        apps_filter=False,
        native_param_counts=True,
        security_status=False,
        downloads_all_time=False,
        default_revision="master",
    ),
}


class SourceConfigError(ValueError):
    """The deployment's source configuration is invalid."""


def validate_source_id(value: str) -> str:
    cleaned = (value or "").strip()
    if not SOURCE_ID_PATTERN.fullmatch(cleaned):
        raise ValueError(
            "Source id must be lowercase letters, digits, and hyphens "
            "(start with a letter or digit, max 32 characters)."
        )
    return cleaned


def _validate_endpoint(value: Any, *, source_id: str) -> str | None:
    if value is None:
        return None
    endpoint = str(value).strip()
    if not endpoint:
        return None
    parsed = urlsplit(endpoint)
    if parsed.scheme not in {"http", "https"}:
        raise SourceConfigError(
            f"Source {source_id!r}: endpoint must start with http:// or https://."
        )
    if not parsed.hostname:
        raise SourceConfigError(f"Source {source_id!r}: endpoint has no host.")
    if parsed.username or parsed.password:
        raise SourceConfigError(
            f"Source {source_id!r}: endpoint must not contain credentials."
        )
    if parsed.query or parsed.fragment:
        raise SourceConfigError(
            f"Source {source_id!r}: endpoint must not contain a query or fragment."
        )
    path = parsed.path.rstrip("/")
    if path:
        raise SourceConfigError(
            f"Source {source_id!r}: endpoint must be an origin, not a path."
        )
    netloc = parsed.netloc
    return f"{parsed.scheme}://{netloc}"


def _validate_token_env(value: Any, *, source_id: str) -> str:
    token_env = str(value).strip() if isinstance(value, str) else ""
    if not token_env or not ENV_NAME_PATTERN.fullmatch(token_env):
        raise SourceConfigError(
            f"Source {source_id!r}: token_env must be a valid environment variable name."
        )
    return token_env


@dataclass(frozen=True)
class SourceProfile:
    id: str
    provider: str
    display_name: str
    endpoint: str | None
    token_env: str
    enabled: bool
    primary: bool

    @property
    def capabilities(self) -> SourceCapabilities:
        return _PROVIDER_CAPABILITIES[self.provider]

    @property
    def token(self) -> str | None:
        return os.environ.get(self.token_env) or None

    @property
    def token_configured(self) -> bool:
        return bool(os.environ.get(self.token_env))

    def health_payload(self) -> dict[str, Any]:
        capabilities = self.capabilities
        return {
            "id": self.id,
            "provider": self.provider,
            "display_name": self.display_name,
            "endpoint": self.endpoint,
            "enabled": self.enabled,
            "primary": self.primary,
            "token_configured": self.token_configured,
            "capabilities": {
                "trending_sort": capabilities.trending_sort,
                "num_parameters_filter": capabilities.num_parameters_filter,
                "apps_filter": capabilities.apps_filter,
                "native_param_counts": capabilities.native_param_counts,
                "security_status": capabilities.security_status,
                "downloads_all_time": capabilities.downloads_all_time,
                "default_revision": capabilities.default_revision,
            },
        }


class SourceRegistry:
    def __init__(self, profiles: list[SourceProfile], primary_id: str | None):
        by_id = {profile.id: profile for profile in profiles}
        if len(by_id) != len(profiles):
            raise SourceConfigError("Source ids must be unique.")
        if not any(profile.enabled for profile in profiles):
            # Closed library: nothing upstream is configured. Boot is
            # allowed; the library serves stored copies and refuses
            # fetches with one honest error.
            self._profiles = profiles
            self._by_id = by_id
            self._primary_id = None
            return
        if primary_id is None:
            raise SourceConfigError("An enabled source requires a primary.")
        if primary_id not in by_id:
            raise SourceConfigError(f"Primary source {primary_id!r} is not enabled.")
        if not by_id[primary_id].enabled:
            raise SourceConfigError(f"Primary source {primary_id!r} is disabled.")
        self._profiles = profiles
        self._by_id = by_id
        self._primary_id = primary_id

    @property
    def primary(self) -> SourceProfile:
        if self._primary_id is None:
            raise SourceConfigError(
                "No upstream sources are enabled; this library serves stored copies only."
            )
        return self._by_id[self._primary_id]

    @property
    def primary_id(self) -> str | None:
        return self._primary_id

    def enabled_sources(self) -> list[SourceProfile]:
        return [profile for profile in self._profiles if profile.enabled]

    def get(self, source_id: str) -> SourceProfile:
        profile = self._by_id.get(source_id)
        if profile is None:
            raise SourceConfigError(f"Unknown source {source_id!r}.")
        if not profile.enabled:
            raise SourceConfigError(f"Source {source_id!r} is disabled.")
        return profile

    def resolve(self, source_id: str | None) -> SourceProfile:
        if source_id is None or not str(source_id).strip():
            return self.primary
        return self.get(validate_source_id(source_id))

    def health_payload(self) -> list[dict[str, Any]]:
        return [profile.health_payload() for profile in self._profiles]


def huggingface_connection(settings: Any, profile: SourceProfile | None) -> tuple[str, str | None]:
    """Use the same endpoint and credential for metadata, planning and transfer."""
    if profile is None:
        return settings.hf_endpoint, settings.hf_token
    endpoint = profile.endpoint or _PROVIDER_DEFAULTS[SOURCE_HUGGINGFACE]["endpoint"]
    token = profile.token
    if profile.token_env == "HF_TOKEN" and token is None:
        token = settings.hf_token
    return endpoint, token


def _built_in_profiles(settings: Any) -> list[SourceProfile]:
    profiles = []
    hf_enabled = not getattr(settings, "disable_huggingface", False)
    hf_endpoint = _validate_endpoint(
        getattr(settings, "hf_endpoint", None) or _PROVIDER_DEFAULTS[SOURCE_HUGGINGFACE]["endpoint"],
        source_id=SOURCE_HUGGINGFACE,
    )
    profiles.append(SourceProfile(
        id=SOURCE_HUGGINGFACE,
        provider=SOURCE_HUGGINGFACE,
        display_name=_PROVIDER_DEFAULTS[SOURCE_HUGGINGFACE]["display_name"],
        endpoint=hf_endpoint,
        token_env="HF_TOKEN",
        enabled=hf_enabled,
        primary=False,
    ))
    ms_token_env = "MODELSCOPE_API_TOKEN"
    if not os.environ.get(ms_token_env) and os.environ.get("MODELSCOPE_TOKEN"):
        ms_token_env = "MODELSCOPE_TOKEN"
    ms_enabled = bool(getattr(settings, "enable_modelscope", False))
    ms_endpoint = _validate_endpoint(
        getattr(settings, "modelscope_endpoint", None), source_id=SOURCE_MODELSCOPE
    )
    profiles.append(SourceProfile(
        id=SOURCE_MODELSCOPE,
        provider=SOURCE_MODELSCOPE,
        display_name=_PROVIDER_DEFAULTS[SOURCE_MODELSCOPE]["display_name"],
        endpoint=ms_endpoint,
        token_env=ms_token_env,
        enabled=ms_enabled,
        primary=False,
    ))
    return profiles


def _parse_sources_json(raw: str) -> list[SourceProfile]:
    try:
        entries = json.loads(raw)
    except json.JSONDecodeError as error:
        raise SourceConfigError(f"SOURCES_JSON is not valid JSON: {error.msg}.") from error
    if not isinstance(entries, list):
        raise SourceConfigError("SOURCES_JSON must be a JSON list of source objects.")
    allowed_keys = {"id", "provider", "display_name", "endpoint", "token_env", "enabled", "primary"}
    profiles: list[SourceProfile] = []
    seen_ids: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise SourceConfigError(f"SOURCES_JSON entry {index + 1} must be an object.")
        unknown = sorted(set(entry) - allowed_keys)
        if unknown:
            hint = ""
            if "token" in unknown or "token_value" in unknown or "access_token" in unknown:
                hint = " Put secrets in environment variables and reference them via token_env."
            raise SourceConfigError(
                f"SOURCES_JSON entry {index + 1} has unsupported keys: {', '.join(unknown)}.{hint}"
            )
        source_id = validate_source_id(str(entry.get("id", "")))
        if source_id in seen_ids:
            raise SourceConfigError(f"SOURCES_JSON: duplicate source id {source_id!r}.")
        seen_ids.add(source_id)
        provider = str(entry.get("provider") or source_id).strip()
        if provider not in KNOWN_PROVIDERS:
            raise SourceConfigError(
                f"Source {source_id!r}: unknown provider {provider!r} "
                f"(expected one of: {', '.join(KNOWN_PROVIDERS)})."
            )
        defaults = _PROVIDER_DEFAULTS[provider]
        display_name = str(entry.get("display_name") or defaults["display_name"]).strip()
        if not display_name or len(display_name) > 64:
            raise SourceConfigError(
                f"Source {source_id!r}: display_name must be 1-64 characters."
            )
        endpoint = _validate_endpoint(
            entry.get("endpoint", defaults["endpoint"]), source_id=source_id
        )
        token_env = _validate_token_env(
            entry.get("token_env", defaults["token_env"]), source_id=source_id
        )
        enabled = entry.get("enabled", True)
        if not isinstance(enabled, bool):
            raise SourceConfigError(f"Source {source_id!r}: enabled must be a boolean.")
        primary = entry.get("primary", False)
        if not isinstance(primary, bool):
            raise SourceConfigError(f"Source {source_id!r}: primary must be a boolean.")
        profiles.append(SourceProfile(
            id=source_id,
            provider=provider,
            display_name=display_name,
            endpoint=endpoint,
            token_env=token_env,
            enabled=enabled,
            primary=primary,
        ))
    return profiles


def build_sources(settings: Any) -> SourceRegistry:
    raw = getattr(settings, "sources_json", None)
    if raw and str(raw).strip():
        profiles = _parse_sources_json(str(raw))
    else:
        profiles = _built_in_profiles(settings)
    enabled = [profile for profile in profiles if profile.enabled]
    if not enabled:
        # Closed-library posture: nothing upstream is configured.
        return SourceRegistry(profiles=profiles, primary_id=None)
    primaries = [profile.id for profile in enabled if profile.primary]
    if len(primaries) > 1:
        raise SourceConfigError(
            f"Multiple sources marked primary: {', '.join(primaries)}."
        )
    if primaries:
        primary_id = primaries[0]
    elif any(profile.id == SOURCE_HUGGINGFACE for profile in enabled):
        primary_id = SOURCE_HUGGINGFACE
    else:
        primary_id = enabled[0].id
    return SourceRegistry(profiles=profiles, primary_id=primary_id)
