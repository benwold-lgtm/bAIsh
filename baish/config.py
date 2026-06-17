"""Config loader — reads ~/.config/baish/config.toml, falls back to defaults."""

import os
import stat
import sys
import tomllib
from pathlib import Path

DEFAULT_CONFIG_PATH = Path("~/.config/baish/config.toml").expanduser()

# Canonical dangerous pattern list — kept here so DEFAULTS and config.example.toml
# stay in sync. Patterns are Python regexes matched case-insensitively against the
# full command string. Use \| to match a literal pipe character.
DANGEROUS_PATTERNS: list[str] = [
    # Recursive deletion — catch both -rf and -r variants
    r"rm\s+-[a-z]*r",
    # Low-level disk / partition tools
    r"dd\s+if=", "mkfs", "fdisk", "parted", "gdisk",
    # Redirect into block devices (with or without space after >)
    r">\s*/dev/",
    # Power / init
    "shutdown", "reboot", "halt", "poweroff",
    # Service disruption
    "systemctl stop", "systemctl disable", "systemctl kill",
    # Database nukes
    "DROP TABLE", "DROP DATABASE", "TRUNCATE",
    # Permission blunders
    "chmod 777",
    # Firewall flush
    r"iptables\s+-F", "nft flush",
    # Signal 9
    "kill -9",
    # Pipe to shell — curl/wget fetching and executing remote code
    r"curl.*\|.*(ba)?sh",
    r"wget.*\|.*(ba)?sh",
    # Generic pipe-to-shell (catches encoded/indirect variants too)
    r"\|\s*(ba)?sh\b",
    # Recursive delete via find
    r"find.*-delete",
]

DEFAULTS: dict = {
    "llm": {
        "provider": "openai_compat",
        "endpoint": "http://localhost:11434/v1",
        "model": "gemma4:26b",
        "api_key": "ollama",
    },
    "shell": {
        "confirm_all": False,
        "history_file": "~/.baish_history",
        "audit_file": "~/.baish_audit.log",
        "context_refresh_minutes": 5,
    },
    "search": {
        "api_key": "",
        "result_count": 5,
        "safe_search": "off",
    },
    "safety": {
        "dangerous_patterns": DANGEROUS_PATTERNS,
    },
    "ssh": {
        "timeout_minutes": 5,
        "hosts": {},
    },
}


def load_config(path: Path | None = None) -> dict:
    config_path = path or Path(os.environ.get("BAISH_CONFIG", str(DEFAULT_CONFIG_PATH)))

    # Deep copy defaults so callers can't mutate them
    config: dict = {k: dict(v) for k, v in DEFAULTS.items()}

    if config_path.exists():
        _warn_if_world_readable(config_path)
        with open(config_path, "rb") as f:
            user_cfg = tomllib.load(f)
        for section, values in user_cfg.items():
            if section in config and isinstance(config[section], dict):
                config[section].update(values)
            else:
                config[section] = values

    # Infer provider from keys when not explicitly set
    llm = config["llm"]
    if "provider" not in llm:
        llm["provider"] = "anthropic" if "endpoint" not in llm else "openai_compat"

    return config


def _warn_if_world_readable(path: Path) -> None:
    try:
        mode = path.stat().st_mode
        if mode & (stat.S_IRGRP | stat.S_IROTH):
            print(
                f"  ⚠  Warning: {path} is readable by group/others and contains API keys.\n"
                f"     Fix with: chmod 600 {path}",
                file=sys.stderr,
            )
    except OSError:
        pass
