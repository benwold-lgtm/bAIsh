"""Tool implementations — the actual functions the agent can call."""

import subprocess
from pathlib import Path

import requests

MAX_OUTPUT_BYTES  = 20_000   # ~5k tokens — cap command output fed back to LLM
MAX_FILE_BYTES    = 32_000   # ~8k tokens — cap file contents
MAX_SNIPPET_CHARS = 300      # per search result — limits prompt-injection surface

# Paths where a silent read could exfiltrate credentials or private keys.
_SENSITIVE_PREFIXES: tuple[Path, ...] = (
    Path.home() / ".ssh",
    Path.home() / ".aws",
    Path.home() / ".gnupg",
    Path.home() / ".config" / "baish",
    Path("/proc"),
    Path("/sys"),
)

_SENSITIVE_FILENAMES: frozenset[str] = frozenset({
    ".netrc", ".env", "credentials",
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
})


def run_command(
    command: str,
    dangerous_patterns: list[str],
    confirm_all: bool = False,
) -> tuple[str, bool]:
    """
    Execute a shell command and return (output, ran).
    Dangerous commands always prompt. confirm_all=True prompts for every command.
    Returns (output, True) on success, (reason, False) if declined.
    """
    from .safety import check_command

    dangers = check_command(command, dangerous_patterns)
    needs_confirm = bool(dangers) or confirm_all

    if needs_confirm:
        if dangers:
            print(f"\n⚠  Agent wants to run a flagged command:")
            print(f"   {command}")
            for d in dangers:
                print(f"   [{d}]")
        else:
            print(f"\n  Agent wants to run: {command}")
        try:
            answer = input("Allow? [y/N] ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            return "User cancelled.", False
        if answer != "y":
            return "User declined to run this command.", False
    else:
        print(f"  $ {command}")

    result = subprocess.run(command, shell=True, text=True, capture_output=True)
    output = (result.stdout + result.stderr).strip()

    if len(output) > MAX_OUTPUT_BYTES:
        output = output[:MAX_OUTPUT_BYTES] + f"\n[... output truncated at {MAX_OUTPUT_BYTES} bytes ...]"

    return output or "(no output)", True


def read_file(path: str, confirm_all: bool = False) -> str:
    """Read a file and return its contents, with a size cap.

    Always prompts before reading files under sensitive paths (SSH keys,
    cloud credentials, etc.). Also prompts when confirm_all is set.
    """
    p = Path(path).expanduser().resolve()

    is_sensitive = (
        any(p.is_relative_to(prefix) for prefix in _SENSITIVE_PREFIXES)
        or p.name in _SENSITIVE_FILENAMES
    )

    if is_sensitive or confirm_all:
        label = "sensitive " if is_sensitive else ""
        print(f"\n⚠  Agent wants to read {label}file: {p}")
        try:
            answer = input("Allow? [y/N] ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            return "User cancelled."
        if answer != "y":
            return "User declined to read this file."
    else:
        print(f"  📄 {p}")

    if not p.exists():
        return f"File not found: {path}"
    if not p.is_file():
        return f"Not a regular file: {path}"

    try:
        raw = p.read_bytes()
    except PermissionError:
        return f"Permission denied: {path}"

    if len(raw) > MAX_FILE_BYTES:
        raw = raw[:MAX_FILE_BYTES]
        suffix = f"\n[... truncated at {MAX_FILE_BYTES} bytes ...]"
    else:
        suffix = ""

    return raw.decode("utf-8", errors="replace") + suffix


def search_web(query: str, api_key: str, count: int = 5, safe_search: str = "off") -> str:
    """Search the web and return formatted results.

    Uses Brave Search if an API key is configured, otherwise falls back to
    DuckDuckGo (no key required). Snippets are capped at MAX_SNIPPET_CHARS
    each to limit prompt-injection surface from adversarial web pages.
    """
    print(f"  🔍 {query}")
    if api_key:
        return _search_brave(query, api_key, count, safe_search)
    return _search_ddg(query, count)


def _truncate(text: str, max_chars: int = MAX_SNIPPET_CHARS) -> str:
    return text[:max_chars] + "…" if len(text) > max_chars else text


def _search_brave(query: str, api_key: str, count: int, safe_search: str) -> str:
    try:
        resp = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "X-Subscription-Token": api_key,
            },
            params={"q": query, "count": count, "safesearch": safe_search},
            timeout=10,
        )
        resp.raise_for_status()
    except requests.RequestException as e:
        return f"Brave search failed: {e}"

    results = resp.json().get("web", {}).get("results", [])
    if not results:
        return "No results found."

    lines = []
    for i, r in enumerate(results, 1):
        title  = _truncate(r.get("title", ""), 120)
        url    = r.get("url", "")
        desc   = r.get("description", "")
        extras = " ".join(r.get("extra_snippets", []))
        body   = _truncate(f"{desc} {extras}".strip())
        lines.append(f"[{i}] {title}\n    URL: {url}\n    {body}")
    return "\n\n".join(lines)


def _search_ddg(query: str, count: int) -> str:
    try:
        import warnings
        from ddgs import DDGS
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            results = DDGS().text(query, max_results=count)
    except Exception as e:
        return f"DuckDuckGo search failed: {e}"

    if not results:
        return "No results found."

    lines = []
    for i, r in enumerate(results, 1):
        title = _truncate(r.get("title", ""), 120)
        url   = r.get("href", "")
        body  = _truncate(r.get("body", ""))
        lines.append(f"[{i}] {title}\n    URL: {url}\n    {body}")
    return "\n\n".join(lines)
