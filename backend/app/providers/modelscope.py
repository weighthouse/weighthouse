"""ModelScope adapter: the same upstream surface, backed by ModelScope.

Metadata reads go straight to the HTTP API (one bounded request per
question, no SDK in the hot path); the worker-side snapshot download
uses the modelscope SDK. Authentication follows the platform: a bearer
token for the OpenAPI surface, plus the m_session_id cookie the legacy
endpoints expect — scoped to the endpoint host, never sent to a CDN.

An unset endpoint probes modelscope.cn then modelscope.ai, once, on
first use; an explicit MODELSCOPE_ENDPOINT is trusted without probing.
"""

from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from ..brand import BRAND
from ..cardsanitize import clean_model_card
from ..config import validate_repo_id
from ..planning import Selection
from .huggingface import (
    _license_from_tags,
    validate_gguf_filename,
    parse_gguf_range,
)

DEFAULT_ENDPOINTS = ("https://modelscope.cn", "https://modelscope.ai")
_REVISION_MAIN = "main"
_REVISION_MASTER = "master"

SORT_MAP = {
    "trending": "default",
    "downloads": "downloads",
    "updated": "last_modified",
    "likes": "likes",
}


def _head_revision(revision: str | None) -> str:
    value = (revision or "").strip()
    if not value or value == _REVISION_MAIN:
        return _REVISION_MASTER
    return value


def _library_name(tags: list[str]) -> str | None:
    for tag in tags:
        if tag.startswith("library:"):
            name = tag.split(":", 1)[1]
            if name == "transformer":
                return "transformers"
            return name
    return None


def _tasks(tags: list[str]) -> list[str]:
    return [tag.split(":", 1)[1] for tag in tags if tag.startswith("task:")]


def _parameter_count(detail: Any) -> int | None:
    params = detail.get("params") if isinstance(detail, dict) else None
    if isinstance(params, int) and params > 0:
        return params
    return None


def _selection_files(files: list[dict[str, Any]], selection: Selection) -> list[dict[str, Any]]:
    from ..planning import selection_covers

    return [entry for entry in files if selection_covers(selection, entry["path"])]


def _parse_parameter_bucket(value: str) -> tuple[float | None, float | None]:
    """Parse 'min:7B,max:32B' style buckets to (min, max) in raw units."""
    low: float | None = None
    high: float | None = None
    for token in str(value or "").split(","):
        token = token.strip()
        if not token:
            continue
        key, _, raw = token.partition(":")
        raw_value = raw.strip().upper()
        multiplier = 1.0
        if raw_value.endswith("B"):
            raw_value, multiplier = raw_value[:-1], 1e9
        elif raw_value.endswith("M"):
            raw_value, multiplier = raw_value[:-1], 1e6
        elif raw_value.endswith("K"):
            raw_value, multiplier = raw_value[:-1], 1e3
        try:
            number = float(raw_value) * multiplier
        except ValueError:
            continue
        if key.strip().lower() == "min":
            low = number
        elif key.strip().lower() == "max":
            high = number
    return low, high


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value else None


class ModelScopeSource:
    def __init__(self, settings: Any, profile: Any):
        self.settings = settings
        self.profile = profile
        self._endpoint = profile.endpoint
        self._token = profile.token
        self._base_url: str | None = None
        headers = {
            "Accept": "application/json",
            "User-Agent": f"{BRAND.slug}/{settings.app_version}",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        self._client = httpx.Client(
            follow_redirects=False,
            timeout=httpx.Timeout(30.0, connect=10.0),
            headers=headers,
        )
        self._anonymous: httpx.Client | None = None

    def _base(self) -> str:
        if self._base_url:
            return self._base_url
        if self._endpoint:
            self._base_url = self._endpoint.rstrip("/")
            self._install_session_cookie(self._base_url)
            return self._base_url
        for candidate in DEFAULT_ENDPOINTS:
            try:
                response = self._client.get(
                    f"{candidate}/openapi/v1/models", params={"page_size": 1}, timeout=10.0
                )
                if response.status_code < 500:
                    self._base_url = candidate
                    break
            except httpx.TransportError:
                continue
        else:
            self._base_url = DEFAULT_ENDPOINTS[0]
        self._install_session_cookie(self._base_url)
        return self._base_url

    def _install_session_cookie(self, base: str) -> None:
        # The endpoint client never hops cross-host (all CDN requests go
        # through the anonymous client), so a host-scoped cookie is safe.
        if not self._token or self._client.cookies.get("m_session_id"):
            return
        host = urlsplit(base).hostname or ""
        if host:
            self._client.cookies.set("m_session_id", self._token, domain=host, path="/")

    def _anonymous_client(self) -> httpx.Client:
        if self._anonymous is None:
            self._anonymous = httpx.Client(
                follow_redirects=False,
                timeout=httpx.Timeout(60.0, connect=10.0),
                headers={"User-Agent": f"{BRAND.slug}/{self.settings.app_version}"},
            )
        return self._anonymous

    def close(self) -> None:
        self._client.close()
        if self._anonymous is not None:
            self._anonymous.close()

    # ------------------------------------------------------------------
    # error plumbing
    # ------------------------------------------------------------------

    @staticmethod
    def _raise_for_api(response: httpx.Response, context: str) -> None:
        status = response.status_code
        if status < 400:
            return
        if status in {401, 403}:
            raise PermissionError(
                f"ModelScope denied access to {context}. "
                "Check MODELSCOPE_API_TOKEN and the repository's approval requirements."
            )
        if status == 404:
            raise FileNotFoundError(f"{context} was not found on ModelScope.")
        if status == 416:
            raise ValueError("The requested byte range is unavailable.")
        raise RuntimeError(f"ModelScope returned status {status} for {context}.")

    def _unwrap_openapi(self, response: httpx.Response, context: str) -> Any:
        self._raise_for_api(response, context)
        try:
            payload = response.json()
        except json.JSONDecodeError as error:
            raise RuntimeError(f"ModelScope returned an unreadable payload for {context}.") from error
        if isinstance(payload, dict) and payload.get("success") is False:
            message = str(payload.get("message") or payload.get("Message") or "").strip()
            raise RuntimeError(f"ModelScope refused {context}: {message or 'unknown error'}")
        return payload.get("data") if isinstance(payload, dict) else payload

    def _unwrap_legacy(self, response: httpx.Response, context: str) -> Any:
        self._raise_for_api(response, context)
        try:
            payload = response.json()
        except json.JSONDecodeError as error:
            raise RuntimeError(f"ModelScope returned an unreadable payload for {context}.") from error
        code = payload.get("Code") if isinstance(payload, dict) else None
        if code != 200:
            message = str(payload.get("Message") or "").strip() if isinstance(payload, dict) else ""
            raise RuntimeError(f"ModelScope refused {context}: {message or code or 'unknown error'}")
        return payload.get("Data")

    def _get_json(self, kind: str, path: str, context: str, *, params: dict | None = None) -> Any:
        url = f"{self._base()}{kind}{path}"
        response = self._client.get(url, params=params)
        return self._unwrap_openapi(response, context) if kind == "/openapi/v1" else self._unwrap_legacy(response, context)

    # ------------------------------------------------------------------
    # serialization
    # ------------------------------------------------------------------

    @staticmethod
    def serialize_model(detail: Any) -> dict[str, Any]:
        if not isinstance(detail, dict):
            raise TypeError("ModelScope detail payload must be an object.")
        model_id = str(detail.get("id") or "")
        tags = list(detail.get("tags") or [])
        tasks = list(detail.get("tasks") or _tasks(tags))
        library_name = _library_name(tags)
        license_name = detail.get("license") or _license_from_tags(tags)
        return {
            "id": model_id,
            "author": detail.get("owner") or (model_id.split("/", 1)[0] if model_id else None),
            "pipeline_tag": tasks[0] if tasks else None,
            "library_name": library_name,
            "tags": tags,
            "downloads": int(detail.get("downloads") or 0),
            "downloads_all_time": int(detail.get("downloads") or 0),
            "likes": int(detail.get("likes") or 0),
            "trending_score": 0.0,
            "last_modified": detail.get("last_modified"),
            "created_at": detail.get("created_at"),
            "private": bool(detail.get("private")),
            "gated": bool(detail.get("gated")),
            "sha": None,
            "license": license_name,
            "parameter_count": _parameter_count(detail),
            "quant_count": None,
        }

    # ------------------------------------------------------------------
    # upstream surface
    # ------------------------------------------------------------------

    def search_models(
        self,
        search: str = "",
        sort: str = "trending",
        task: str = "",
        library: str = "",
        app: str = "",
        parameters: str = "",
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        if app:
            raise ValueError("ModelScope has no app-compatibility filter (it is Hugging Face-specific).")
        bounded = max(1, min(limit, 50))
        params: dict[str, Any] = {
            "search": search or None,
            "sort": SORT_MAP.get(sort, "default"),
            "task": task or None,
            "library": library or None,
            "page_number": 1,
            "page_size": bounded,
        }
        params = {key: value for key, value in params.items() if value is not None}
        data = self._get_json("/openapi/v1", "/models", search or "model search", params=params)
        models = data.get("models") if isinstance(data, dict) else data
        if not isinstance(models, list):
            return []
        items = [self.serialize_model(item) for item in models]
        if parameters:
            low, high = _parse_parameter_bucket(parameters)
            items = [
                item for item in items
                if (item["parameter_count"] is not None)
                and (low is None or item["parameter_count"] >= low)
                and (high is None or item["parameter_count"] <= high)
            ]
        return items

    def _uncap_file_listing(
        self, repo_id: str, revision: str, entries: list[dict[str, Any]] | None
    ) -> list[dict[str, Any]]:
        # The flat listing caps at 3000 entries; past that we list each
        # top-level directory instead, which stays correct for huge repos.
        if not entries or len(entries) < 3000:
            return entries or []
        merged: dict[str, dict[str, Any]] = {}
        for entry in entries:
            entry_path = entry.get("Path") or entry.get("Name") or ""
            if entry_path:
                merged[str(entry_path)] = entry
        subdirs = {
            str(entry.get("Path") or "").split("/", 1)[0]
            for entry in entries
            if str(entry.get("Type") or "blob") == "tree"
        }
        for subdir in sorted(subdirs):
            if not subdir:
                continue
            child = self._get_json(
                "/api/v1",
                f"/models/{repo_id}/repo/files",
                f"files of {repo_id} in {subdir}",
                params={"Revision": revision, "Recursive": "True", "Root": subdir},
            )
            for entry in child.get("Files") or [] if isinstance(child, dict) else []:
                entry_path = entry.get("Path") or entry.get("Name") or ""
                if entry_path:
                    merged[str(entry_path)] = entry
        return list(merged.values())

    def _revision_sha(self, repo_id: str, revision: str | None) -> str | None:
        validated = validate_repo_id(repo_id)
        data = self._get_json(
            "/api/v1", f"/models/{validated}/revisions", f"revisions of {validated}"
        )
        revisions = data.get("RevisionMap") if isinstance(data, dict) else {}
        branches = revisions.get("Branches") or []
        tags = revisions.get("Tags") or []
        wanted = _head_revision(revision)
        for branch in branches:
            if branch.get("Revision") == wanted or branch.get("Sha") == wanted:
                return branch.get("Sha")
        for tag in tags:
            if tag.get("Revision") == wanted or tag.get("Sha") == wanted:
                return tag.get("Sha")
        if branches and wanted == _REVISION_MASTER:
            return branches[0].get("Sha")
        return wanted if wanted and len(wanted) >= 40 else None

    def model_summary(self, repo_id: str, revision: str | None = None) -> dict[str, Any]:
        validated = validate_repo_id(repo_id)
        detail = self._get_json(
            "/openapi/v1", f"/models/{validated.split('/', 1)[0]}/{validated.split('/', 1)[1]}",
            f"summary of {validated}",
        )
        summary = self.serialize_model(detail)
        summary["sha"] = self._revision_sha(validated, revision)
        summary["revision"] = _head_revision(revision)
        return summary

    def model_details(self, repo_id: str, revision: str | None = None) -> dict[str, Any]:
        validated = validate_repo_id(repo_id)
        effective = _head_revision(revision)
        owner, name = validated.split("/", 1)
        detail = self._get_json("/openapi/v1", f"/models/{owner}/{name}", f"details of {validated}")
        sha = self._revision_sha(validated, effective)
        files_payload = self._get_json(
            "/api/v1",
            f"/models/{validated}/repo/files",
            f"files of {validated}",
            params={"Revision": effective, "Recursive": "True"},
        )
        entries = files_payload.get("Files") if isinstance(files_payload, dict) else []
        entries = self._uncap_file_listing(validated, effective, entries)
        files = []
        total = 0
        for entry in entries or []:
            if str(entry.get("Type") or "blob") != "blob":
                continue
            path = str(entry.get("Path") or entry.get("Name") or "")
            if not path:
                continue
            size = int(entry.get("Size") or 0)
            total += size
            files.append({
                "path": path,
                "size": size,
                "blob_id": entry.get("Sha256"),
            })
        files.sort(key=lambda item: (-item["size"], item["path"]))
        result = self.serialize_model(detail)
        result.update(
            {
                "sha": sha,
                "revision": effective,
                "files": files,
                "total_bytes": total,
                "file_count": len(files),
                "security_status": None,
                "source_url": f"{self._base()}/{validated}",
            }
        )
        return result

    def read_model_card(self, repo_id: str, revision: str | None = None) -> str | None:
        validated = validate_repo_id(repo_id)
        effective = _head_revision(revision)
        url = f"{self._base()}/{validated}/resolve/{effective}/README.md"
        try:
            response = self._get_with_redirects(url, context=f"card of {validated}")
        except FileNotFoundError:
            return None
        if response is None:
            return None
        try:
            text = response.read().decode("utf-8", errors="replace")[:120_000]
        except Exception:
            return None
        return clean_model_card(text)

    def read_gguf_range(
        self,
        repo_id: str,
        filename: str,
        revision: str | None,
        range_header: str | None,
    ) -> dict[str, Any]:
        validated_repo = validate_repo_id(repo_id)
        validated_filename = validate_gguf_filename(filename)
        start, end = parse_gguf_range(range_header)
        effective = _head_revision(revision)
        url = f"{self._base()}/api/v1/models/{validated_repo}/repo"
        headers = {
            "Accept": "application/octet-stream",
            "Accept-Encoding": "identity",
            "Range": f"bytes={start}-{end}",
            "User-Agent": f"{BRAND.slug}/{self.settings.app_version}",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"

        with self._stream_no_auth_leak(url, headers, params={"Revision": effective, "FilePath": validated_filename}) as response:
            if response.status_code in {401, 403}:
                raise PermissionError(
                    "ModelScope denied access to this GGUF file. Check MODELSCOPE_API_TOKEN and repository approval state."
                )
            if response.status_code == 404:
                raise FileNotFoundError("The selected GGUF file was not found.")
            if response.status_code == 416:
                raise ValueError("The requested GGUF header range is unavailable.")
            if response.status_code not in {200, 206}:
                raise RuntimeError(f"ModelScope returned status {response.status_code} for the GGUF header.")
            if response.status_code == 200 and start != 0:
                raise RuntimeError("The remote file server does not support byte ranges.")
            expected = end - start + 1
            content = bytearray()
            for chunk in response.iter_bytes():
                content.extend(chunk)
                if len(content) > expected:
                    raise RuntimeError("The remote file server ignored the bounded GGUF range request.")
            result_headers = {
                "Accept-Ranges": "bytes",
                "Cache-Control": "private, max-age=3600",
                "Vary": "Range",
            }
            content_range = response.headers.get("Content-Range")
            if content_range:
                result_headers["Content-Range"] = content_range
            return {
                "content": bytes(content),
                "headers": result_headers,
                "status_code": response.status_code,
            }

    def list_files_for_plan(
        self,
        repo_id: str,
        revision: str | None,
        selection: Selection,
    ) -> list[dict[str, Any]]:
        details = self.model_details(repo_id, revision)
        return _selection_files(details["files"], selection)

    # ------------------------------------------------------------------
    # redirect hygiene: never leak the token off the endpoint host
    # ------------------------------------------------------------------

    def _get_with_redirects(self, url: str, *, context: str) -> httpx.Response | None:
        base = self._base()
        base_host = urlsplit(base).hostname or ""
        response = self._client.get(url)
        hops = 0
        while response.status_code in {301, 302, 307, 308} and hops < 3:
            location = response.headers.get("Location")
            response.close()
            if not location:
                return None
            target = httpx.URL(location)
            if target.host == base_host:
                response = self._client.get(str(target))
            else:
                response = self._anonymous_client().get(str(target))
            hops += 1
        self._raise_for_api(response, context)
        return response

    def _stream_no_auth_leak(self, url: str, headers: dict[str, str], *, params: dict[str, str]):
        request = self._client.build_request("GET", url, params=params, headers=headers)
        response = self._client.send(request, stream=True)
        hops = 0
        base_host = urlsplit(self._base()).hostname or ""
        while response.status_code in {301, 302, 307, 308} and hops < 3:
            location = response.headers.get("Location")
            response.close()
            if not location:
                break
            target = httpx.URL(location)
            if target.host == base_host:
                response = self._client.send(
                    self._client.build_request("GET", str(target), params=params, headers=headers),
                    stream=True,
                )
            else:
                # Same request, same bytes, minus our credentials: the CDN
                # sees the Range and User-Agent, never the token.
                anonymous = self._anonymous_client()
                forwarded = {
                    key: value
                    for key, value in headers.items()
                    if key.lower() != "authorization"
                }
                response = anonymous.send(
                    anonymous.build_request("GET", str(target), headers=forwarded),
                    stream=True,
                )
            hops += 1
        return _StreamingResponse(response)


class _StreamingResponse:
    """Minimal stream wrapper so the GGUF range path reads like HF's."""

    def __init__(self, response: httpx.Response):
        self._response = response
        self.status_code = response.status_code
        self.headers = response.headers

    def __enter__(self) -> "_StreamingResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        self._response.close()

    def iter_bytes(self):
        yield from self._response.iter_bytes()


def dry_run_file(entry: dict[str, Any], commit_hash: str) -> Any:
    """Adapt a ModelScope file entry to the planner's duck-typed shape."""

    @dataclass
    class _DryRunFile:
        filename: str
        file_size: int
        is_cached: bool
        will_download: bool
        commit_hash: str

    return _DryRunFile(
        filename=entry["path"],
        file_size=entry["size"],
        is_cached=False,
        will_download=True,
        commit_hash=commit_hash,
    )
