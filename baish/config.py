"""Config loader — reads ~/.config/baish/config.toml, falls back to defaults."""

import os
import stat
import sys
import tomllib
from pathlib import Path

DEFAULT_CONFIG_PATH = Path("~/.config/baish/config.toml").expanduser()

# Canonical dangerous-command rules — kept here so DEFAULTS and config.example.toml
# stay in sync. Each rule pairs a regex (matched case-insensitively against the full
# command) with a plain-language reason shown at the [y/N] prompt. Patterns target
# the *operation* regardless of flag spelling — e.g. the delete rule catches both
# `rm -rf` and `rm --recursive --force`. Use \| to match a literal pipe character.
DANGEROUS_RULES: list[tuple[str, str]] = [
    (r"\brm\b[^;|&]*(--recursive|--force|\s-[a-zA-Z]*[rf])",
     "Recursive or forced delete — can permanently erase files and folders"),
    (r"--no-preserve-root",
     "Targets the root filesystem (/) — removes rm's built-in safety guard"),
    (r"\bdd\b\s+if=",
     "Raw disk write (dd) — can overwrite a whole disk or partition irrecoverably"),
    (r"\bmkfs",
     "Formats a filesystem — erases everything on the target device"),
    (r"\b(fdisk|parted|gdisk)\b",
     "Partition editor — can destroy partition tables and the data behind them"),
    (r">\s*/dev/",
     "Redirects output into a device file — can corrupt a disk or partition"),
    (r"\b(shutdown|reboot|halt|poweroff)\b",
     "Powers off or reboots the machine"),
    (r"\bsystemctl\s+(stop|disable|kill|mask)\b",
     "Stops, disables, or masks a system service — may take something offline"),
    (r"\b(DROP\s+TABLE|DROP\s+DATABASE|TRUNCATE)\b",
     "Destroys database tables or their contents"),
    (r"\bchmod\b[^;|&]*777",
     "Makes files world-writable (chmod 777) — a serious security hole"),
    (r"\b(iptables\s+-F|nft\s+flush)\b",
     "Flushes firewall rules — can expose the host or cut off your own access"),
    (r"\bkill\b[^;|&]*(-9|-s?\s*KILL)\b",
     "Force-kills a process (SIGKILL) — no chance for a clean shutdown"),
    (r"\b(curl|wget)\b[^;|&]*\|\s*(ba|z|k)?sh\b",
     "Pipes downloaded content straight into a shell — runs unverified remote code"),
    (r"\|\s*(ba|z|k)?sh\b",
     "Pipes output into a shell — can execute generated or unverified code"),
    (r"(ba|z|k)?sh\b\s*<<<",
     "Feeds a here-string into a shell — can execute generated or unverified code"),
    (r":\s*\(\s*\)\s*\{.*\}\s*;\s*:",
     "Fork bomb — spawns processes until the machine is unusable"),
    (r"\bfind\b[^;|&]*-delete\b",
     "Deletes every file matched by find"),
    (r"\beval\b",
     "eval runs a constructed string as code — hides what actually executes"),
]

# Derived views: the plain pattern list (back-compat with the `dangerous_patterns`
# config key) and a pattern -> reason lookup used to explain the [y/N] prompt.
DANGEROUS_PATTERNS: list[str] = [pattern for pattern, _ in DANGEROUS_RULES]
DANGEROUS_REASONS: dict[str, str] = {pattern: reason for pattern, reason in DANGEROUS_RULES}

DEFAULTS: dict = {
    "llm": {
        "provider": "openai_compat",
        "endpoint": "http://localhost:11434/v1",
        "model": "qwen2.5-coder:32b",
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
        "strict_host_keys": False,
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

    # Custom safety rules are additive: anything in `extra_dangerous_patterns` is
    # appended to the active list, so a user never silently loses the built-in
    # protections by adding one of their own. (Setting `dangerous_patterns`
    # directly still fully replaces the list — for advanced users who want that.)
    extra = config["safety"].pop("extra_dangerous_patterns", None)
    if extra:
        config["safety"]["dangerous_patterns"] = (
            list(config["safety"]["dangerous_patterns"]) + list(extra)
        )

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
