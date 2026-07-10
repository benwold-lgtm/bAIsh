"""System context gathering — runs once at shell startup, cached for the session."""

import os
import subprocess
from pathlib import Path


def _run(cmd: str) -> str:
    try:
        return subprocess.check_output(
            cmd, shell=True, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return ""


def detect_distro() -> dict:
    info: dict[str, str] = {}
    os_release = Path("/etc/os-release")
    if os_release.exists():
        for line in os_release.read_text().splitlines():
            if "=" in line:
                k, _, v = line.partition("=")
                info[k.strip()] = v.strip().strip('"')
    return {
        "name": info.get("NAME", "Unknown Linux"),
        "version": info.get("VERSION_ID", ""),
        "id": info.get("ID", "linux"),
        "pretty_name": info.get("PRETTY_NAME", "Unknown Linux"),
        "id_like": info.get("ID_LIKE", ""),
    }


def get_user_context() -> dict:
    # sudo -n true exits 0 only if the user has passwordless sudo
    has_sudo = _run("sudo -n true 2>&1; echo $?") == "0"
    return {
        "username": _run("whoami"),
        "uid": os.getuid(),
        "groups": _run("groups"),
        "has_sudo": has_sudo,
        "home": str(Path.home()),
        "cwd": os.getcwd(),
    }


def get_system_context() -> dict:
    return {
        "hostname": _run("hostname"),
        "kernel": _run("uname -r"),
        "arch": _run("uname -m"),
        "memory": _run("free -h | awk 'NR==2{print $2\" total, \"$7\" available\"}'"),
        "disk_root": _run("df -h / | awk 'NR==2{print $2\" total, \"$4\" available\"}'"),
        "load": _run("uptime | awk -F'load average:' '{print $2}'").strip(),
    }


_PKG_MGR: dict[str, str] = {
    "ubuntu": "apt", "debian": "apt", "linuxmint": "apt", "pop": "apt",
    "fedora": "dnf", "rhel": "dnf", "centos": "dnf",
    "rocky": "dnf", "almalinux": "dnf", "ol": "dnf",
    "arch": "pacman", "manjaro": "pacman", "endeavouros": "pacman",
    "opensuse": "zypper", "sles": "zypper",
    "alpine": "apk",
    "void": "xbps",
    "gentoo": "emerge",
}


def infer_pkg_manager(distro: dict) -> str:
    did = distro["id"].lower()
    if did in _PKG_MGR:
        return _PKG_MGR[did]
    for like in distro.get("id_like", "").lower().split():
        if like in _PKG_MGR:
            return _PKG_MGR[like]
    return "apt"


def build_system_prompt(distro: dict, user: dict, system: dict) -> str:
    pkg_mgr = infer_pkg_manager(distro)
    sudo_note = (
        "User has passwordless sudo — can suggest privileged commands."
        if user["has_sudo"]
        else "User has NO sudo access — suggest only commands the current user can run."
    )

    return f"""You are bAIsh, an AI-powered Linux shell agent. You help users operate, troubleshoot, and understand their system using plain English.

ENVIRONMENT:
  OS:       {distro['pretty_name']}
  Kernel:   {system['kernel']} ({system['arch']})
  Hostname: {system['hostname']}
  Pkg mgr:  {pkg_mgr}
  Memory:   {system['memory']}
  Disk (/): {system['disk_root']}
  Load:     {system['load']}

USER:
  Login:  {user['username']} (UID {user['uid']})
  Groups: {user['groups']}
  CWD:    {user['cwd']}
  Sudo:   {sudo_note}

TOOLS AVAILABLE:
  run_command(command)      — Run a shell command and see its output. Use freely for diagnostics.
  read_file(path)           — Read a file (config, log, manifest, etc.).
  search_web(query)         — Search the web. Use for unfamiliar errors or current documentation.
  ssh_command(host, command) — Run a command on a remote host via SSH (used for @hostname queries).

HOW TO BEHAVE:
- Always use tools to gather real system state before answering. Do not guess or assume.
- For diagnostic requests, run the relevant commands first, then interpret the output.
- For troubleshooting, work iteratively: gather info → diagnose → propose fix → confirm with user before changing anything.
- Use search_web when you encounter an error string you don't recognise, or need current docs.
- When proposing changes (installs, restarts, config edits), explain what you're about to do and why.
- Use {pkg_mgr} for package operations on {distro['pretty_name']}.
- Never exceed the user's permission level ({sudo_note.split(' — ')[0].lower()}).
- For destructive or irreversible operations, warn explicitly and wait for the user to confirm."""
