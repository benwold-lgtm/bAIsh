"""Tool implementations — the actual functions the agent can call."""

import subprocess
import time
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional

import requests

MAX_OUTPUT_BYTES  = 20_000   # ~5k tokens — cap command output fed back to LLM
MAX_FILE_BYTES    = 32_000   # ~8k tokens — cap file contents
MAX_SNIPPET_CHARS = 300      # per search result — limits prompt-injection surface
SSH_TIMEOUT_MINUTES = 5      # Keep SSH connections alive for this many minutes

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


class _SSHAuthCache:
    """Cache recent SSH authentications to avoid repeated tests within timeout window."""

    def __init__(self, timeout_minutes: int = SSH_TIMEOUT_MINUTES):
        self.timeout = timedelta(minutes=timeout_minutes)
        self.verified_hosts = {}  # key: (host, user) -> timestamp of last successful auth

    def is_recently_verified(self, host: str, user: str) -> bool:
        """Check if we've recently authenticated to this host."""
        key = (host, user)
        if key not in self.verified_hosts:
            return False
        if datetime.now() - self.verified_hosts[key] < self.timeout:
            return True
        # Entry expired, remove it
        del self.verified_hosts[key]
        return False

    def mark_verified(self, host: str, user: str) -> None:
        """Mark a host as recently verified."""
        self.verified_hosts[(host, user)] = datetime.now()

    def clear_expired(self) -> None:
        """Remove expired cache entries."""
        now = datetime.now()
        expired = [k for k, ts in self.verified_hosts.items() if now - ts >= self.timeout]
        for k in expired:
            del self.verified_hosts[k]


# Global SSH authentication cache
_ssh_auth_cache = _SSHAuthCache()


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
            for reason in dangers:
                print(f"   ↳ {reason}")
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


def ssh_command(
    host: str,
    command: str,
    user: Optional[str] = None,
    key_path: Optional[str] = None,
    ssh_hosts_config: dict = None,
    dangerous_patterns: list[str] = None,
    confirm_all: bool = False,
    audit_log_fn=None,
    auth_cache_minutes: Optional[int] = None,
    strict_host_keys: bool = False,
) -> tuple[str, bool]:
    """
    Execute a command on a remote host via SSH.

    Args:
        host: Hostname or IP address
        command: Shell command to execute remotely
        user: SSH username (optional, will prompt if not provided)
        key_path: Path to SSH private key (optional)
        ssh_hosts_config: Dict of pre-configured hosts from config
        dangerous_patterns: List of dangerous command patterns
        confirm_all: Confirm all commands before running
        audit_log_fn: Function to call for audit logging
        auth_cache_minutes: How long a successful auth is remembered
            ([ssh] timeout_minutes in config; 0 = re-verify every command)
        strict_host_keys: Verify remote host keys against known_hosts
            ([ssh] strict_host_keys in config; off by default for home-lab use)

    Returns:
        (output, success) tuple
    """
    try:
        ssh_hosts_config = ssh_hosts_config or {}
        dangerous_patterns = dangerous_patterns or []
        if auth_cache_minutes is not None:
            _ssh_auth_cache.timeout = timedelta(minutes=auth_cache_minutes)

        # Look up in pre-configured hosts if not provided
        if host in ssh_hosts_config:
            host_cfg = ssh_hosts_config[host]
            if not user:
                user = host_cfg.get("user")
            if not key_path:
                key_path = host_cfg.get("key")
            host = host_cfg.get("host", host)  # Allow aliasing

        # Prompt for username if still not provided
        if not user:
            try:
                user = input(f"SSH username for {host}: ").strip()
            except (KeyboardInterrupt, EOFError):
                # Not in interactive mode or user cancelled
                msg = f"Username required for {host} (run in interactive mode to be prompted, or pre-configure in config.toml under [ssh.hosts])"
                if audit_log_fn:
                    audit_log_fn(f"SSH_FAILED: {host} — no username provided")
                return msg, False

            if not user:
                msg = "Username required."
                if audit_log_fn:
                    audit_log_fn(f"SSH_FAILED: {host} — no username provided")
                return msg, False

        # Check for dangerous patterns
        from .safety import check_command
        dangers = check_command(command, dangerous_patterns)
        needs_confirm = bool(dangers) or confirm_all

        if needs_confirm:
            if dangers:
                print(f"\n⚠  Agent wants to run a flagged command on {user}@{host}:")
                print(f"   {command}")
                for reason in dangers:
                    print(f"   ↳ {reason}")
            else:
                print(f"\n  Agent wants to run on {user}@{host}: {command}")
            try:
                answer = input("Allow? [y/N] ").strip().lower()
            except (KeyboardInterrupt, EOFError):
                msg = "User cancelled."
                if audit_log_fn:
                    audit_log_fn(f"SSH_CANCELLED: {user}@{host}")
                return msg, False
            if answer != "y":
                msg = "User declined to run this command."
                if audit_log_fn:
                    audit_log_fn(f"SSH_DECLINED: {user}@{host} — {command}")
                return msg, False
        else:
            print(f"  $ {user}@{host}: {command}")

        # Build SSH command arguments. Host-key verification is off by default
        # (home-lab convenience); [ssh] strict_host_keys = true restores the
        # normal known_hosts check so a machine-in-the-middle is detectable.
        if strict_host_keys:
            ssh_args = ["-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"]
        else:
            ssh_args = ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null"]
        if key_path:
            key_expanded = Path(key_path).expanduser()
            if not key_expanded.exists():
                msg = f"SSH key not found: {key_path}"
                if audit_log_fn:
                    audit_log_fn(f"SSH_FAILED: {user}@{host} — {msg}")
                return msg, False
            ssh_args.extend(["-i", str(key_expanded)])

        # Test connectivity if we haven't recently verified this host
        if not _ssh_auth_cache.is_recently_verified(host, user):
            test_cmd = ["ssh"] + ssh_args + [f"{user}@{host}", "echo 'SSH test'"]
            try:
                result = subprocess.run(test_cmd, capture_output=True, text=True, timeout=5)
                if result.returncode != 0:
                    stderr = result.stderr.lower()
                    if "permission denied" in stderr or "authentication failed" in stderr:
                        msg = f"SSH authentication failed for {user}@{host}"
                    else:
                        msg = f"SSH connection failed: {result.stderr.strip()}"
                    if audit_log_fn:
                        audit_log_fn(f"SSH_FAILED: {user}@{host} — {msg}")
                    return msg, False
                # Auth successful, mark it
                _ssh_auth_cache.mark_verified(host, user)
            except subprocess.TimeoutExpired:
                msg = f"SSH connection to {user}@{host} timed out"
                if audit_log_fn:
                    audit_log_fn(f"SSH_FAILED: {user}@{host} — {msg}")
                return msg, False
            except Exception as e:
                msg = f"SSH connection error: {e}"
                if audit_log_fn:
                    audit_log_fn(f"SSH_FAILED: {user}@{host} — {str(e)}")
                return msg, False

        # Execute command via SSH
        try:
            cmd = ["ssh"] + ssh_args + [f"{user}@{host}", command]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            output = (result.stdout + result.stderr).strip()

            if len(output) > MAX_OUTPUT_BYTES:
                output = output[:MAX_OUTPUT_BYTES] + f"\n[... output truncated at {MAX_OUTPUT_BYTES} bytes ...]"

            if audit_log_fn:
                audit_log_fn(f"SSH_RAN: {user}@{host} — {command}")

            return output or "(no output)", True

        except subprocess.TimeoutExpired:
            msg = f"Remote command timed out on {user}@{host}"
            if audit_log_fn:
                audit_log_fn(f"SSH_TIMEOUT: {user}@{host} — {command}")
            return msg, False
        except Exception as e:
            msg = f"SSH command execution failed: {e}"
            if audit_log_fn:
                audit_log_fn(f"SSH_ERROR: {user}@{host} — {str(e)}")
            return msg, False

    except Exception as e:
        # Catch-all for unexpected errors
        msg = f"Unexpected SSH error: {e}"
        if audit_log_fn:
            audit_log_fn(f"SSH_ERROR: {host} — {str(e)}")
        return msg, False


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
