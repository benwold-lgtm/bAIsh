"""bAIsh interactive REPL — the main shell loop."""

import os
import stat
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.styles import Style

from .config import load_config
from .context import detect_distro, get_user_context, get_system_context, build_system_prompt
from .llm import LLMClient
from .agent import Agent

_STYLE = Style.from_dict({
    "ai": "#00cc44 bold",
    "dim": "#666666",
})

# Shell built-ins and structural tokens that reliably indicate a shell command
_SHELL_BUILTINS = frozenset([
    "cd", "exit", "quit", "clear", "pwd", "export", "unset",
    "source", "alias", "unalias", "help", "history",
    "ls", "cat", "grep", "find", "awk", "sed", "curl", "wget",
    "ssh", "scp", "rsync", "git", "docker", "kubectl", "systemctl",
    "journalctl", "apt", "dnf", "pacman", "pip", "python3", "python",
    "sudo", "su", "chmod", "chown", "mkdir", "rmdir", "rm", "mv", "cp",
    "touch", "echo", "printf", "tee", "less", "more", "head", "tail",
    "ps", "top", "htop", "kill", "pkill", "df", "du", "mount", "umount",
    "ip", "ifconfig", "ping", "netstat", "ss", "nc", "nmap",
])


def _extract_ssh_host(text: str) -> tuple[str, Optional[str]]:
    """
    Extract @hostname prefix from input.
    Returns (remaining_text, hostname).
    Example: "@gpu-node what's my CPU?" -> ("what's my CPU?", "gpu-node")
    """
    text = text.strip()
    if text.startswith("@"):
        parts = text.split(None, 1)
        if len(parts) == 2:
            hostname = parts[0][1:]  # Remove the @ prefix
            remaining = parts[1]
            return remaining, hostname
        elif len(parts) == 1:
            # Just "@hostname" with no query
            hostname = parts[0][1:]
            return "", hostname
    return text, None


def _looks_like_nl(text: str) -> bool:
    """Heuristic: return True if input reads as natural language rather than a shell command."""
    text = text.strip()
    if not text:
        return False

    first = text.split()[0].lower().lstrip("./")

    # Definite command indicators
    if first in _SHELL_BUILTINS:
        return False
    if text[0] in "$!|&;({":
        return False
    if "=" in first and not first.startswith("-"):  # VAR=value assignment
        return False

    # Looks like a sentence: 3+ words with no leading flags or path separators
    words = text.split()
    if len(words) >= 3:
        no_flags = not any(w.startswith("-") for w in words[:3])
        no_path = not any("/" in w for w in words[:2])
        if no_flags and no_path:
            return True

    return False


def _ensure_private_file(path: Path) -> None:
    """Create file if needed and enforce 0o600 permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=True)
    current = path.stat().st_mode & 0o777
    if current != 0o600:
        path.chmod(0o600)


class BAIshShell:
    def __init__(self, config_path: Path | None = None):
        self.config = load_config(config_path)
        self.llm = LLMClient(self.config)
        self.conversation: list[dict] = []
        self._dangerous_patterns: list[str] = self.config["safety"]["dangerous_patterns"]

        # Gather system context once at startup
        self.distro = detect_distro()
        self.user_ctx = get_user_context()
        self.system_ctx = get_system_context()
        self.system_prompt = build_system_prompt(self.distro, self.user_ctx, self.system_ctx)

        self.agent = Agent(self.llm, self.config, audit_log_fn=self._log)

        # Readline history (prompt_toolkit) — private, no sensitive content
        history_path = Path(self.config["shell"]["history_file"]).expanduser()
        _ensure_private_file(history_path)
        self._history_path = history_path

        # Audit log — separate file, also private
        audit_path = Path(self.config["shell"].get("audit_file", "~/.baish_audit.log")).expanduser()
        _ensure_private_file(audit_path)
        self._audit_path = audit_path

        self.session = PromptSession(
            history=FileHistory(str(history_path)),
            style=_STYLE,
        )

    # ------------------------------------------------------------------
    # Prompt
    # ------------------------------------------------------------------

    def _prompt(self) -> HTML:
        cwd = Path.cwd()
        home = Path.home()
        display = "~" + str(cwd)[len(str(home)):] if str(cwd).startswith(str(home)) else str(cwd)
        host = self.system_ctx["hostname"]
        user = self.user_ctx["username"]
        return HTML(f"<ai>(AI)</ai> <dim>{user}@{host}:{display}$</dim> ")

    # ------------------------------------------------------------------
    # Audit log
    # ------------------------------------------------------------------

    def _log(self, entry: str) -> None:
        ts = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        with open(self._audit_path, "a") as f:
            f.write(f"[{ts}] {entry}\n")

    # ------------------------------------------------------------------
    # Agent dispatch
    # ------------------------------------------------------------------

    def _run_agent(self, user_input: str) -> None:
        """Route a natural language query through the agentic tool-use loop."""
        # Check for @hostname prefix
        query, ssh_host = _extract_ssh_host(user_input)

        if not query:
            print("No query provided after @hostname.")
            return

        self._log(f"AGENT: {user_input}")

        # If remote host specified, inject context into the query
        if ssh_host:
            context = f"[Execute this query on remote host: {ssh_host}]\n"
            augmented_query = context + query
        else:
            augmented_query = query

        self.agent.run(augmented_query, self.system_prompt, self.conversation)

    def _run_direct(self, command: str) -> None:
        """Execute a shell command directly, handling cd in-process."""
        stripped = command.strip()
        if stripped.startswith("cd"):
            parts = stripped.split(None, 1)
            target = Path(parts[1]).expanduser() if len(parts) > 1 else Path.home()
            try:
                os.chdir(target)
                self.user_ctx["cwd"] = str(Path.cwd())
            except (FileNotFoundError, NotADirectoryError) as e:
                print(f"cd: {e}")
            return
        subprocess.run(command, shell=True)

    # ------------------------------------------------------------------
    # Public interface (used by __main__ for one-shot mode)
    # ------------------------------------------------------------------

    def one_shot(self, query: str) -> None:
        self._run_agent(query)

    # ------------------------------------------------------------------
    # Interactive REPL
    # ------------------------------------------------------------------

    def run(self) -> None:
        print(
            f"bAIsh  |  {self.distro['pretty_name']}  |  model: {self.llm.model}\n"
            "Type in plain English or use normal shell commands. 'exit' or Ctrl-D to quit.\n"
        )

        while True:
            try:
                user_input = self.session.prompt(self._prompt()).strip()
            except KeyboardInterrupt:
                print()
                continue
            except EOFError:
                print("\nExiting bAIsh.")
                break

            if not user_input:
                continue

            low = user_input.lower()
            if low in ("exit", "quit"):
                print("Exiting bAIsh.")
                break

            self._log(f"INPUT: {user_input}")

            if _looks_like_nl(user_input):
                self._run_agent(user_input)
            else:
                self._run_direct(user_input)
