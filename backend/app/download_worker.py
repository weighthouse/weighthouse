from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from huggingface_hub import snapshot_download as hf_snapshot_download


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download one repository snapshot.")
    parser.add_argument("--source", choices=("huggingface", "modelscope"), default="huggingface")
    parser.add_argument("--repo-id", required=True)
    parser.add_argument("--revision", default=None)
    parser.add_argument("--target", required=True)
    parser.add_argument("--endpoint", default=None)
    parser.add_argument("--allow-patterns", default="[]")
    parser.add_argument("--ignore-patterns", default="[]")
    parser.add_argument("--workers", type=int, default=4)
    return parser.parse_args()


def decode_patterns(raw: str) -> list[str] | None:
    values = json.loads(raw)
    if not isinstance(values, list):
        raise ValueError("Download patterns must be a JSON list.")
    cleaned = [str(value).strip() for value in values if str(value).strip()]
    return cleaned or None


def main() -> None:
    args = parse_args()
    allow_patterns = decode_patterns(args.allow_patterns)
    ignore_patterns = decode_patterns(args.ignore_patterns)
    if args.source == "modelscope":
        from modelscope_hub.compat.snapshot_download import snapshot_download as ms_snapshot_download

        revision = args.revision or "master"
        options = {
            "model_id": args.repo_id,
            "revision": revision,
            "local_dir": Path(args.target),
            "allow_patterns": allow_patterns,
            "ignore_patterns": ignore_patterns,
            "max_workers": max(1, min(args.workers, 16)),
            "token": os.getenv("MODELSCOPE_API_TOKEN") or None,
        }
        if args.endpoint:
            options["endpoint"] = args.endpoint
        if os.getenv("MODELSCOPE_CACHE"):
            options["cache_dir"] = os.environ["MODELSCOPE_CACHE"]
        ms_snapshot_download(**options)
        return
    revision = args.revision or "main"
    hf_snapshot_download(
        repo_id=args.repo_id,
        revision=revision,
        local_dir=Path(args.target),
        token=os.getenv("HF_TOKEN") or False,
        endpoint=args.endpoint,
        allow_patterns=allow_patterns,
        ignore_patterns=ignore_patterns,
        max_workers=max(1, min(args.workers, 16)),
    )


if __name__ == "__main__":
    main()
