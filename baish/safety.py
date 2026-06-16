"""Safety gate — classifies commands as dangerous and extracts them from LLM responses."""

import re


def check_command(command: str, patterns: list[str]) -> list[str]:
    """Return list of matched dangerous pattern descriptions for a command."""
    matched = []
    lower = command.lower()
    for pattern in patterns:
        # Treat pattern as a plain substring for simple cases,
        # fall back to regex for entries containing regex metacharacters.
        try:
            if re.search(pattern, lower, re.IGNORECASE):
                matched.append(pattern)
        except re.error:
            if pattern.lower() in lower:
                matched.append(pattern)
    return matched


def extract_commands(llm_response: str) -> list[str]:
    """Pull executable lines from the ```bash ... ``` block in an LLM response."""
    commands: list[str] = []
    in_block = False
    for line in llm_response.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_block = not in_block
            continue
        if in_block and stripped and not stripped.startswith("#"):
            commands.append(stripped)
    return commands
