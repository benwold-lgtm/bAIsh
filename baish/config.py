"""Config loader — reads ~/.config/baish/config.toml, falls back to defaults."""

import os
import tomllib
from pathlib import Path

DEFAULT_CONFIG_PATH = Path("~/.config/baish/config.toml").expanduser()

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
        "context_refresh_minutes": 5,
    },
    "search": {
        "api_key": "",
        "result_count": 5,
        "safe_search": "off",
    },
    "safety": {
        "dangerous_patterns": [
            "rm -rf", "dd if=", "mkfs", "fdisk", "parted", "gdisk",
            "shutdown", "reboot", "halt", "poweroff",
            "systemctl stop", "systemctl disable", "systemctl kill",
            "> /dev/", "DROP TABLE", "DROP DATABASE", "TRUNCATE",
            "chmod 777", "iptables -F", "nft flush", "kill -9",
        ],
    },
}


def load_config(path: Path | None = None) -> dict:
    config_path = path or Path(os.environ.get("BAISH_CONFIG", str(DEFAULT_CONFIG_PATH)))

    # Deep copy defaults so callers can't mutate them
    config: dict = {k: dict(v) for k, v in DEFAULTS.items()}

    if config_path.exists():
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
