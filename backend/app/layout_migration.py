"""One-shot migration: flat storage layout → per-source nesting.

Copies that predate sources live at ``<root>/<owner>/<repo>``; every
source-aware deployment nests under ``<root>/<source>/<owner>/<repo>``.
This tool moves them. It is deliberately an operator action, not a
startup hook: it refuses to run while any download is queued,
preparing, downloading, or paused, and an aborted run can be re-run
safely — the journal in the data directory reconciles the files and
the database.

Run it with the service stopped:

    python -m app.layout_migration --dry-run     # plan only, changes nothing
    python -m app.layout_migration --apply       # perform the moves

``--hash-verify`` additionally re-hashes every file byte-for-byte after
the copy across filesystems (expensive; the default check is size and
file count per file).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from .config import Settings, validate_repo_id
from .database import Database
from .locations import find_location, parse_locations
from .sources import SOURCE_HUGGINGFACE, SOURCE_ID_PATTERN
import hashlib

JOURNAL_NAME = "layout-migration.jsonl"


def _log(message: str) -> None:
    print(message, flush=True)


def _same_filesystem(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_dev == b.stat().st_dev
    except OSError:
        return False


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_copy(source: Path, target: Path, *, hash_verify: bool) -> list[str]:
    problems: list[str] = []
    source_files = {
        item.relative_to(source).as_posix(): item
        for item in source.rglob("*")
        if item.is_file() and not item.is_symlink()
    }
    target_files = {
        item.relative_to(target).as_posix(): item
        for item in target.rglob("*")
        if item.is_file() and not item.is_symlink()
    }
    for name, src in source_files.items():
        dst = target_files.get(name)
        if dst is None:
            problems.append(f"missing file after copy: {name}")
            continue
        if dst.stat().st_size != src.stat().st_size:
            problems.append(f"size drift after copy: {name}")
            continue
        if hash_verify and _hash_file(src) != _hash_file(dst):
            problems.append(f"content drift after copy: {name}")
    for name in target_files.keys() - source_files.keys():
        problems.append(f"unexpected extra file after copy: {name}")
    return problems


def _acquire_lock(data_dir: Path) -> Path:
    lock = data_dir / "layout-migration.lock"
    for _ in range(2):
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                holder = int(lock.read_text(encoding="utf-8").strip().split()[0])
                if holder <= 1:
                    raise ValueError("implausible pid")
                os.kill(holder, 0)
            except (OSError, ValueError, ProcessLookupError):
                lock.unlink(missing_ok=True)
                continue
            raise SystemExit(
                f"Another layout migration is running (pid in {lock}). "
                "Wait for it to finish, or remove the lock if it crashed."
            ) from None
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(f"{os.getpid()}\n")
        return lock
    raise SystemExit("Could not acquire the migration lock; check the data directory.")


def _reconcile_journal(database: Database, journal: Path) -> int:
    entries = _load_journal(journal)
    done = {
        (entry.get("source"), entry.get("repo_id"), entry.get("to"))
        for entry in entries
        if entry.get("phase") == "done"
    }
    reconciled = 0
    for entry in entries:
        if entry.get("phase") != "moved":
            continue
        key = (entry.get("source"), entry.get("repo_id"), entry.get("to"))
        if key in done:
            continue
        row = database.get_local_model(entry["repo_id"], source=entry["source"])
        if not row:
            continue
        target = Path(entry["to"])
        if target.is_dir() and not (Path(entry["from"]).is_dir()):
            if row.get("relative_path") != f"{entry['source']}/{entry['repo_id']}":
                database.update_local_model_relative_path(
                    entry["source"], entry["repo_id"], f"{entry['source']}/{entry['repo_id']}"
                )
                reconciled += 1
            _journal(journal, {**entry, "phase": "done", "reconciled": True})
    return reconciled


def _journal(path: Path, entry: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"ts": time.time(), **entry}, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _load_journal(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def _plan(
    settings: Settings,
    database: Database,
    locations: list,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for model in database.list_local_models():
        if model.get("storage_backend") != "filesystem":
            continue
        source = str(model.get("source") or SOURCE_HUGGINGFACE)
        if not SOURCE_ID_PATTERN.fullmatch(source):
            source = SOURCE_HUGGINGFACE
        repo_id = model["repo_id"]
        try:
            validate_repo_id(repo_id)
        except ValueError:
            continue
        relative = str(model.get("relative_path") or "").strip("/")
        target_relative = f"{source}/{repo_id}"
        if relative == target_relative:
            continue
        declared = find_location(locations, model.get("location"))
        root = (declared or locations[0]).root
        current = root / relative if relative else root / repo_id
        target = root / target_relative
        size = int(model.get("size_bytes") or 0)
        rows.append(
            {
                "source": source,
                "repo_id": repo_id,
                "location": model.get("location") or "primary",
                "from": str(current),
                "to": str(target),
                "target_relative": target_relative,
                "bytes": size,
                "missing_dir": not current.is_dir(),
            }
        )
    return rows


def run(argv: list[str] | None = None, *, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="Plan only; change nothing.")
    parser.add_argument("--apply", action="store_true", help="Perform the moves.")
    parser.add_argument("--hash-verify", action="store_true", help="Hash files after cross-filesystem copies (slow).")
    parser.add_argument("--skip-verify", action="store_true", help="Skip the post-copy file check (not recommended).")
    args = parser.parse_args(argv)

    if not args.dry_run and not args.apply:
        parser.error("Pick one: --dry-run or --apply.")
    if args.dry_run and args.apply:
        parser.error("--dry-run and --apply are mutually exclusive.")

    settings = settings or Settings()
    database = Database(settings.database_target)
    database.initialize()

    lock = _acquire_lock(settings.data_dir) if args.apply else None
    try:
        return _run(args, settings, database)
    finally:
        if lock is not None:
            lock.unlink(missing_ok=True)


def _run(args: argparse.Namespace, settings: Settings, database: Database) -> int:
    active = database.unfinished_downloads() + database.paused_downloads()
    if active:
        _log(f"Refusing to migrate while {len(active)} download job(s) are unfinished.")
        _log("Let them finish or cancel them first.")
        return 2

    journal = settings.data_dir / JOURNAL_NAME
    reconciled = 0
    if args.apply:
        reconciled = _reconcile_journal(database, journal)
        if reconciled:
            _log(f"Re-applied {reconciled} database update(s) from an interrupted run.")

    locations, _ = parse_locations(
        settings.locations_json, default_root=settings.model_storage
    )
    plan = _plan(settings, database, locations)
    if not plan:
        _log("Nothing to migrate: the storage layout is already nested.")
        return 0

    collisions = [row for row in plan if Path(row["to"]).exists()]
    movable = [row for row in plan if not row["missing_dir"]]
    _log(f"{len(plan)} cop{'y' if len(plan) == 1 else 'ies'} planned, "
         f"{len(movable)} movable, {len(plan) - len(movable)} missing from disk.")
    for row in plan:
        note = " (missing on disk, skipped)" if row["missing_dir"] else ""
        _log(f"  {row['source']:12} {row['repo_id']:50} {row['from']} -> {row['to']}{note}")
    if collisions:
        _log("")
        _log(f"Refusing to start: {len(collisions)} target(s) already exist:")
        for row in collisions:
            _log(f"  {row['to']}")
        return 2

    if args.dry_run:
        _log("")
        _log("Dry run only — run again with --apply to perform the moves.")
        return 0

    failures = 0
    for row in movable:
        current = Path(row["from"])
        target = Path(row["to"])
        entry = {
            "source": row["source"],
            "repo_id": row["repo_id"],
            "from": str(current),
            "to": str(target),
            "location": row["location"],
        }
        _log(f"moving {row['source']}/{row['repo_id']} ...")
        _journal(journal, {**entry, "phase": "planned"})
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if _same_filesystem(current, target.parent):
                if target.exists():
                    raise RuntimeError(f"target exists: {target}")
                os.replace(current, target)
            else:
                staging = target.with_name(f"{target.name}.migrating-{os.getpid()}")
                if staging.exists():
                    shutil.rmtree(staging)
                shutil.copytree(current, staging, symlinks=True)
                if not args.skip_verify:
                    problems = _verify_copy(current, staging, hash_verify=args.hash_verify)
                    if problems:
                        shutil.rmtree(staging, ignore_errors=True)
                        _journal(journal, {**entry, "phase": "failed", "problems": problems})
                        failures += 1
                        _log(f"  copy verification failed, source left in place: {problems[:3]}")
                        continue
                os.replace(staging, target)
                shutil.rmtree(current)
        except OSError as error:
            _journal(journal, {**entry, "phase": "failed", "error": str(error)})
            failures += 1
            _log(f"  failed: {error}")
            continue
        _journal(journal, {**entry, "phase": "moved"})
        database.update_local_model_relative_path(
            row["source"], row["repo_id"], row["target_relative"]
        )
        _journal(journal, {**entry, "phase": "done"})
        # Prune now-empty owner/org directories (best effort).
        parent = current.parent
        while parent != parent.parent:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    done = sum(1 for entry in _load_journal(journal) if entry.get("phase") == "done")
    _log("")
    _log(f"Journal: {journal}")
    _log(f"Done entries so far: {done}. Failures this run: {failures}.")
    if failures:
        return 1

    missing = [row for row in plan if row["missing_dir"]]
    if missing:
        _log(f"{len(missing)} record(s) point at a missing directory; rescan the library to reconcile.")
    _log("Migration complete. Restart the service and rescan the library.")
    return 0


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
