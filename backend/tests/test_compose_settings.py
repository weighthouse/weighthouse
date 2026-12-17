"""Keep the documented .env interface wired to the distributed Compose files."""

import re
from pathlib import Path

import yaml

from app.brand import BRAND

ROOT = Path(__file__).resolve().parents[2]


def test_example_settings_are_consumed_by_compose():
    # Include commented examples, since opt-in settings usually ship commented.
    example = (ROOT / ".env.example").read_text()
    names = set(re.findall(r"^(?:# *)?([A-Z][A-Z0-9_]*)=", example, re.MULTILINE))
    base = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"][BRAND.slug]
    postgres = yaml.safe_load((ROOT / "docker-compose.postgres.yml").read_text())["services"]
    # Host-only options and the optional database service have different targets.
    targets = {
        "APP_PORT": base["ports"],
        "MODEL_STORAGE_PATH": base["volumes"],
        "PUID": base["user"],
        "PGID": base["user"],
    }
    missing = []
    for name in sorted(names):
        if name.startswith("POSTGRES_"):
            target = postgres["postgres"]["environment"].get(name)
        else:
            target = targets.get(name, base["environment"].get(name))
        if not re.search(r"\$\{" + name + r"[:}]", str(target)):
            missing.append(name)
    assert not missing, f"Compose ignores these .env.example settings: {missing}"


def test_hub_audit_and_xet_remain_opt_in():
    env = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"][BRAND.slug]["environment"]
    for name, default in {
        "ENABLE_XET": "0",
        "HUB_ENABLED": "false",
        "HUB_PROVIDERS": "hf,modelscope",
        "AUDIT_LOG_ENABLED": "false",
        "AUDIT_LOG_STDOUT": "false",
        "AUDIT_RETENTION_DAYS": "90",
    }.items():
        assert env[name] == "${" + name + ":-" + default + "}"
