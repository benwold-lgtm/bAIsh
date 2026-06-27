"""Safety gate — flags dangerous commands with a plain-language reason.

The gate is enforced on the execution path (tools.run_command / tools.ssh_command
call check_command before anything runs). check_command returns human-readable
reasons — not raw regexes — so the [y/N] prompt explains *why* a command is
flagged, which matters most for less-experienced users.
"""

import re

from .config import DANGEROUS_REASONS

# Shown for custom rules a user added via extra_dangerous_patterns /
# dangerous_patterns that have no built-in reason of their own.
_GENERIC_REASON = "Matches a dangerous-command rule from your config"


def check_command(command: str, patterns: list[str]) -> list[str]:
    """Return plain-language reasons for every dangerous rule a command matches.

    `patterns` is the configured regex list (config['safety']['dangerous_patterns']).
    Built-in patterns resolve to a human-readable reason; user-added patterns fall
    back to a generic one. Matching is case-insensitive against the full command.
    Returns an empty list when nothing matches. Reasons are de-duplicated so a
    command that trips two overlapping rules isn't explained twice.
    """
    reasons: list[str] = []
    seen: set[str] = set()
    for pattern in patterns:
        try:
            matched = re.search(pattern, command, re.IGNORECASE) is not None
        except re.error:
            # A malformed custom pattern degrades to a plain substring check
            # rather than silently disabling the rule.
            matched = pattern.lower() in command.lower()
        if matched:
            reason = DANGEROUS_REASONS.get(pattern, _GENERIC_REASON)
            if reason not in seen:
                seen.add(reason)
                reasons.append(reason)
    return reasons
