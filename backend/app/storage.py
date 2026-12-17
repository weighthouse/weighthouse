from __future__ import annotations

import json
import os
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from urllib.parse import urlsplit, urlunsplit

from .config import Settings, repository_path, validate_repo_id
from .sources import SOURCE_HUGGINGFACE, SOURCE_ID_PATTERN, validate_source_id
from .indexer import UNSAFE_EXTENSIONS
from .library_files import LEGACY_PART_SUFFIXES, PART_SUFFIX
from .manifests import (
    MANIFEST_FILENAMES,
    MANIFEST_FILENAME,
    read_manifest,
    write_manifest,
)


# Transient partial files. The first suffix is what this code writes; the
# legacy names are recognized so interrupted transfers from older versions
# are never synced or indexed as content.
PART_SUFFIXES = (PART_SUFFIX, *LEGACY_PART_SUFFIXES)


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, str) and value:
        return value
    return datetime.now(timezone.utc).isoformat()


def _safe_relative_key(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if (
        not value
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ValueError("S3 object key escapes the repository cache.")
    return path


def _public_endpoint(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname or ""
        if parsed.port:
            hostname = f"{hostname}:{parsed.port}"
        return urlunsplit((parsed.scheme, hostname, parsed.path, "", ""))
    except ValueError:
        return "[invalid endpoint]"


class FilesystemModelStorage:
    backend = "filesystem"
    remote = False

    def __init__(self, settings: Settings):
        self.settings = settings

    def health(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "enabled": False,
            "connected": True,
            "bucket": None,
            "prefix": None,
            "endpoint": None,
            "error": None,
        }

    def sync_repository(
        self, repo_id: str, root: Path, *, source: str = SOURCE_HUGGINGFACE
    ) -> str | None:
        return None

    def delete_repository(self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE) -> None:
        return None

    def discover_repositories(self) -> list[dict[str, Any]]:
        return []

    def repository_manifest(self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE) -> dict[str, Any] | None:
        return None

    def list_repository_files(
        self, repo_id: str, limit: int = 500, *, source: str = SOURCE_HUGGINGFACE
    ) -> dict[str, Any] | None:
        return None

    def restore_repository(
        self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE
    ) -> Path:
        raise ValueError("This model is not stored in S3.")

    def evict_repository_cache(
        self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE
    ) -> None:
        raise ValueError("Filesystem models do not have a separate durable copy.")


class S3ModelStorage(FilesystemModelStorage):
    backend = "s3"
    remote = True

    def __init__(
        self,
        settings: Settings,
        client: Any | None = None,
        transfer_config: Any | None = None,
    ):
        super().__init__(settings)
        if not settings.s3_bucket:
            raise ValueError("S3_BUCKET is required when MODEL_STORAGE_BACKEND=s3.")
        if settings.s3_addressing_style not in {"auto", "path", "virtual"}:
            raise ValueError("S3_ADDRESSING_STYLE must be auto, path, or virtual.")
        if bool(settings.s3_access_key_id) != bool(settings.s3_secret_access_key):
            raise ValueError(
                "S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY must be configured together."
            )
        self.bucket = settings.s3_bucket
        self.prefix = settings.s3_prefix
        self.endpoint = settings.s3_endpoint_url
        self._lock = threading.RLock()
        if client is None:
            try:
                import boto3
                from boto3.s3.transfer import TransferConfig
                from botocore.config import Config
            except ImportError as error:
                raise RuntimeError(
                    "S3 storage requires boto3. Install backend requirements first."
                ) from error
            client_options: dict[str, Any] = {
                "service_name": "s3",
                "use_ssl": settings.s3_use_ssl,
                "verify": settings.s3_verify_ssl,
                "config": Config(
                    connect_timeout=3,
                    read_timeout=10,
                    retries={"max_attempts": 5, "mode": "standard"},
                    s3={"addressing_style": settings.s3_addressing_style},
                ),
            }
            if settings.s3_endpoint_url:
                client_options["endpoint_url"] = settings.s3_endpoint_url
            if settings.s3_region:
                client_options["region_name"] = settings.s3_region
            if settings.s3_access_key_id:
                client_options["aws_access_key_id"] = settings.s3_access_key_id
            if settings.s3_secret_access_key:
                client_options["aws_secret_access_key"] = settings.s3_secret_access_key
            if settings.s3_session_token:
                client_options["aws_session_token"] = settings.s3_session_token
            client = boto3.client(**client_options)
            chunk_bytes = settings.s3_multipart_chunk_mb * 1024**2
            transfer_config = TransferConfig(
                multipart_threshold=chunk_bytes,
                multipart_chunksize=chunk_bytes,
                max_concurrency=settings.s3_max_concurrency,
                use_threads=True,
            )
        self.client = client
        self.transfer_config = transfer_config

    def _prefix(self, value: str = "") -> str:
        parts = [part for part in (self.prefix, value.strip("/")) if part]
        return "/".join(parts)

    def _repo_prefix(self, repo_id: str, source: str) -> str:
        # A dot cannot start an owner name. Even a flat repo called
        # huggingface/acme can never contain a new copy's prefix.
        path = f".sources/{validate_source_id(source)}/{validate_repo_id(repo_id)}"
        return self._prefix(path) + "/"

    def _legacy_prefix(self, repo_id: str) -> str:
        return self._prefix(validate_repo_id(repo_id)) + "/"

    def remote_uri(self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE) -> str:
        return f"s3://{self.bucket}/{self._repo_prefix(repo_id, source).rstrip('/')}"

    def _objects(self, prefix: str) -> Iterable[dict[str, Any]]:
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            yield from page.get("Contents") or []

    def _delete_keys(self, keys: Iterable[str]) -> None:
        batch: list[dict[str, str]] = []
        for key in keys:
            batch.append({"Key": key})
            if len(batch) == 1000:
                self.client.delete_objects(
                    Bucket=self.bucket,
                    Delete={"Objects": batch, "Quiet": True},
                )
                batch = []
        if batch:
            self.client.delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": batch, "Quiet": True},
            )

    def _transfer_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if self.transfer_config is not None:
            options["Config"] = self.transfer_config
        return options

    def _upload_options(self) -> dict[str, Any]:
        options = self._transfer_options()
        if self.settings.s3_storage_class:
            options["ExtraArgs"] = {"StorageClass": self.settings.s3_storage_class}
        return options

    def health(self) -> dict[str, Any]:
        error = None
        connected = False
        try:
            self.client.list_objects_v2(
                Bucket=self.bucket,
                Prefix=self._prefix(),
                MaxKeys=1,
            )
            connected = True
        except Exception as exception:
            error = str(exception).strip() or exception.__class__.__name__
            for secret in (
                self.settings.s3_access_key_id,
                self.settings.s3_secret_access_key,
                self.settings.s3_session_token,
            ):
                if secret:
                    error = error.replace(secret, "[redacted]")
            error = error[:300]
        return {
            "backend": self.backend,
            "enabled": True,
            "connected": connected,
            "bucket": self.bucket,
            "prefix": self.prefix,
            "endpoint": _public_endpoint(self.endpoint),
            "error": error,
        }

    def _local_files(self, root: Path) -> list[tuple[Path, str]]:
        files: list[tuple[Path, str]] = []
        for current, directories, names in os.walk(root):
            directories[:] = [
                name
                for name in directories
                if name not in {".cache", "__pycache__"} and not name.startswith(".")
            ]
            for name in names:
                path = Path(current) / name
                if (
                    path.is_symlink()
                    or any(name.endswith(suffix) for suffix in PART_SUFFIXES)
                ):
                    continue
                files.append((path, path.relative_to(root).as_posix()))
        return files

    def sync_repository(
        self, repo_id: str, root: Path, *, source: str = SOURCE_HUGGINGFACE
    ) -> str:
        validated = validate_repo_id(repo_id)
        expected_root = repository_path(validated, self.settings.model_storage, source=source)
        if root.resolve() != expected_root:
            raise ValueError("Repository cache path does not match its repository ID.")
        manifest = read_manifest(root)
        if not manifest or manifest.get("status") != "complete":
            raise ValueError("A complete repository manifest is required for S3 sync.")
        if manifest.get("repo_id") != validated or self._manifest_source(manifest) != source:
            raise ValueError("Repository manifest does not match the requested source and ID.")
        manifest["source"] = source

        config_path = root / "config.json"
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
            if not isinstance(config, dict):
                config = {}
        except (OSError, json.JSONDecodeError):
            config = {}
        manifest["storage_backend"] = "s3"
        manifest["remote_uri"] = self.remote_uri(validated, source=source)
        manifest["config"] = {
            "architectures": config.get("architectures"),
            "model_type": config.get("model_type"),
            "torch_dtype": config.get("torch_dtype"),
            "vocab_size": config.get("vocab_size"),
        }
        if not manifest.get("pipeline_tag") and config.get("model_type"):
            manifest["pipeline_tag"] = config["model_type"]
        manifest_path = write_manifest(root, manifest)

        with self._lock:
            repo_prefix = self._repo_prefix(validated, source)
            manifest_key = repo_prefix + MANIFEST_FILENAME
            self._delete_keys(repo_prefix + name for name in MANIFEST_FILENAMES)
            local_files = self._local_files(root)
            intended_keys = {f"{repo_prefix}{relative}" for _, relative in local_files}
            for path, relative in local_files:
                if relative in MANIFEST_FILENAMES:
                    continue
                self.client.upload_file(
                    str(path),
                    self.bucket,
                    f"{repo_prefix}{relative}",
                    **self._upload_options(),
                )
            existing_keys = {item["Key"] for item in self._objects(repo_prefix)}
            self._delete_keys(existing_keys - intended_keys)
            self.client.upload_file(
                str(manifest_path),
                self.bucket,
                manifest_key,
                **self._upload_options(),
            )
        return self.remote_uri(validated, source=source)

    @staticmethod
    def _manifest_source(manifest: dict[str, Any]) -> str | None:
        # Before multi-source support, downloads had no source field.
        source = manifest.get("source", SOURCE_HUGGINGFACE)
        if isinstance(source, str) and SOURCE_ID_PATTERN.fullmatch(source):
            return source
        return None

    def _read_manifest(self, prefix: str) -> dict[str, Any] | None:
        for name in MANIFEST_FILENAMES:
            try:
                response = self.client.get_object(Bucket=self.bucket, Key=prefix + name)
            except Exception as error:
                # A permissions or network failure must never redirect a read
                # to an older flat copy.
                code = getattr(error, "response", {}).get("Error", {}).get("Code")
                if isinstance(error, KeyError) or code in {"NoSuchKey", "404", "NotFound"}:
                    continue
                raise
            with response["Body"] as body:
                try:
                    manifest = json.loads(body.read())
                except ValueError:
                    return {}
            return manifest if isinstance(manifest, dict) else {}
        return None

    def _resolve(self, repo_id: str, source: str) -> tuple[str, dict[str, Any]] | None:
        for prefix in (self._repo_prefix(repo_id, source), self._legacy_prefix(repo_id)):
            manifest = self._read_manifest(prefix)
            if manifest is None:
                continue
            if manifest.get("repo_id") != repo_id or self._manifest_source(manifest) != source:
                return None
            return prefix, manifest
        return None

    def delete_repository(self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE) -> None:
        with self._lock:
            # Delete a matching flat predecessor first so it cannot reappear
            # on the next scan. An unowned legacy prefix is never swept.
            legacy = self._legacy_prefix(repo_id)
            prefix = self._repo_prefix(repo_id, source)
            old = self._read_manifest(legacy)
            if old and old.get("repo_id") == repo_id and self._manifest_source(old) == source:
                self._delete_keys([item["Key"] for item in self._objects(legacy)])
            self._delete_keys([item["Key"] for item in self._objects(prefix)])

    def repository_manifest(
        self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE
    ) -> dict[str, Any] | None:
        resolved = self._resolve(repo_id, source)
        return resolved[1] if resolved else None

    def discover_repositories(self) -> list[dict[str, Any]]:
        root_prefix = f"{self._prefix()}/" if self._prefix() else ""
        records: list[dict[str, Any]] = []
        candidates = {}
        for item in self._objects(root_prefix):
            key = item.get("Key") or ""
            if key.endswith(tuple(f"/{name}" for name in MANIFEST_FILENAMES)):
                candidates[key.rsplit("/", 1)[0] + "/"] = item

        for prefix, item in candidates.items():
            parts = prefix[len(root_prefix):-1].split("/")
            if len(parts) == 4 and parts[0] == ".sources":
                path_source = parts[1]
            elif len(parts) == 2:
                path_source = None
            else:
                continue
            repo_id = "/".join(parts[-2:])
            try:
                validate_repo_id(repo_id)
            except ValueError:
                continue
            manifest = self._read_manifest(prefix) or {}
            source = self._manifest_source(manifest)
            if not source or (path_source is not None and path_source != source):
                continue
            if manifest.get("repo_id") != repo_id or manifest.get("status") != "complete":
                continue
            # Match _resolve even if the new manifest is unreadable.
            if path_source is None and self._repo_prefix(repo_id, source) in candidates:
                continue
            cache_root = repository_path(repo_id, self.settings.model_storage, source=source)
            cached = read_manifest(cache_root).get("status") == "complete"
            records.append(
                {
                    "repo_id": repo_id,
                    "source": source,
                    "relative_path": f"{source}/{repo_id}",
                    "size_bytes": int(manifest.get("total_bytes") or 0),
                    "file_count": int(manifest.get("file_count") or 0),
                    "modified_at": (
                        manifest.get("uploaded_at")
                        or manifest.get("downloaded_at")
                        or _iso(item.get("LastModified"))
                    ),
                    "downloaded_at": manifest.get("downloaded_at"),
                    "revision": manifest.get("revision"),
                    "sha": manifest.get("sha"),
                    "partial_update": manifest.get("partial_update", False),
                    "pipeline_tag": manifest.get("pipeline_tag"),
                    "library_name": manifest.get("library_name"),
                    "license": manifest.get("license"),
                    "tags": manifest.get("tags") or [],
                    "config": manifest.get("config") or {},
                    "source_url": manifest.get("source_url"),
                    "owner_id": manifest.get("owner_id"),
                    "managed": True,
                    "storage_backend": "s3",
                    "cached": cached,
                    "remote_uri": f"s3://{self.bucket}/{prefix.rstrip('/')}",
                }
            )
        return records

    def list_repository_files(
        self, repo_id: str, limit: int = 500, *, source: str = SOURCE_HUGGINGFACE
    ) -> dict[str, Any] | None:
        resolved = self._resolve(repo_id, source)
        if not resolved or resolved[1].get("status") != "complete":
            return None
        prefix, _ = resolved
        files: list[dict[str, Any]] = []
        unsafe_count = 0
        for item in self._objects(prefix):
            key = item.get("Key") or ""
            relative = key[len(prefix) :]
            if not relative:
                continue
            _safe_relative_key(relative)
            unsafe = PurePosixPath(relative).suffix.lower() in UNSAFE_EXTENSIONS
            unsafe_count += int(unsafe)
            files.append(
                {
                    "path": relative,
                    "size": int(item.get("Size") or 0),
                    "modified_at": _iso(item.get("LastModified")),
                    "unsafe_serialization": unsafe,
                }
            )
            if len(files) >= limit:
                break
        if not files:
            return None
        files.sort(key=lambda file: (-file["size"], file["path"]))
        return {
            "files": files,
            "unsafe_file_count": unsafe_count,
            "truncated": len(files) >= limit,
        }

    def restore_repository(
        self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE
    ) -> Path:
        validated = validate_repo_id(repo_id)
        with self._lock:
            resolved = self._resolve(validated, source)
            if not resolved or resolved[1].get("status") != "complete":
                raise FileNotFoundError("A complete S3 copy of this repository was not found.")
            prefix, _ = resolved
            objects = list(self._objects(prefix))
            if not objects:
                raise FileNotFoundError("The S3 repository is empty.")
            root = repository_path(validated, self.settings.model_storage, source=source)
            root.mkdir(parents=True, exist_ok=True)
            ordered = sorted(
                objects,
                key=lambda item: (
                    item.get("Key", "").endswith(
                        tuple(f"/{name}" for name in MANIFEST_FILENAMES)
                    ),
                    item.get("Key", ""),
                ),
            )
            for item in ordered:
                key = item.get("Key") or ""
                relative_value = key[len(prefix) :]
                if not relative_value:
                    continue
                relative = _safe_relative_key(relative_value)
                target = root.joinpath(*relative.parts)
                resolved_parent = target.parent.resolve()
                if root != resolved_parent and root not in resolved_parent.parents:
                    raise ValueError("S3 object key escapes the repository cache.")
                target.parent.mkdir(parents=True, exist_ok=True)
                partial = target.with_name(f".{target.name}{PART_SUFFIX}")
                if target.is_symlink() or partial.is_symlink():
                    raise ValueError("S3 restore cannot overwrite a symbolic link.")
                self.client.download_file(
                    self.bucket,
                    key,
                    str(partial),
                    **self._transfer_options(),
                )
                partial.replace(target)
        return root

    def evict_repository_cache(
        self, repo_id: str, *, source: str = SOURCE_HUGGINGFACE
    ) -> None:
        with self._lock:
            manifest = self.repository_manifest(repo_id, source=source)
            if not manifest or manifest.get("status") != "complete":
                raise ValueError("The local cache cannot be removed until S3 has a complete copy.")
            root = repository_path(repo_id, self.settings.model_storage, source=source)
            if root.exists():
                shutil.rmtree(root)


def create_model_storage(settings: Settings) -> FilesystemModelStorage:
    if settings.model_storage_backend == "filesystem":
        return FilesystemModelStorage(settings)
    if settings.model_storage_backend == "s3":
        return S3ModelStorage(settings)
    raise ValueError("MODEL_STORAGE_BACKEND must be filesystem or s3.")
