"""Tool implementations — the actual functions the agent can call."""

import subprocess
from pathlib import Path

import requests

MAX_OUTPUT_BYTES = 20_000   # ~5k tokens — cap command output fed back to LLM
MAX_FILE_BYTES   = 32_000   # ~8k tokens — cap file contents


def run_command(command: str, dangerous_patterns: list[str]) -> tuple[str, bool]:
    """
    Execute a shell command and return (output, ran).
    Safe commands auto-execute. Dangerous commands prompt for confirmation.
    Returns (output, True) on success, (reason, False) if declined.
    """
    from .safety import check_command

    dangers = check_command(command, dangerous_patterns)
    if dangers:
        print(f"\n⚠  Agent wants to run a flagged command:")
        print(f"   {command}")
        for d in dangers:
            print(f"   [{d}]")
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


def read_file(path: str) -> str:
    """Read a file and return its contents, with a size cap."""
    p = Path(path).expanduser().resolve()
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
    DuckDuckGo (no key required).
    """
    print(f"  🔍 {query}")
    if api_key:
        return _search_brave(query, api_key, count, safe_search)
    return _search_ddg(query, count)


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
        title  = r.get("title", "")
        url    = r.get("url", "")
        desc   = r.get("description", "")
        extras = " ".join(r.get("extra_snippets", []))
        body   = f"{desc} {extras}".strip()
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
        title = r.get("title", "")
        url   = r.get("href", "")
        body  = r.get("body", "")
        lines.append(f"[{i}] {title}\n    URL: {url}\n    {body}")
    return "\n\n".join(lines)
