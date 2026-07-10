# bAIsh — Ben's AI Shell

An AI-powered Linux shell. Type plain English — bAIsh runs an agentic loop that gathers real system state, executes diagnostics, and interprets results, all from your terminal.

```
(AI) user@host:~$ my kubernetes pod keeps restarting, what's wrong?
  $ kubectl get pods -A
  $ kubectl describe pod api-6d4b8f9c7-xk2p9 -n production
  $ kubectl logs api-6d4b8f9c7-xk2p9 -n production --previous
  🔍 OOMKilled kubernetes pod memory limit

The pod is being OOMKilled — it's hitting its memory limit (256Mi) and the
kernel is terminating it. Increase the memory limit in your deployment:

  resources:
    limits:
      memory: "512Mi"

Shall I apply that change? [y/N]
```

bAIsh routes natural language to an LLM that can call four tools: `run_command`, `read_file`, `search_web`, and `ssh_command`. It works with any OpenAI-compatible endpoint (Ollama, OpenAI, Groq, Together, Mistral) or Anthropic directly.

---

## Requirements

- Python 3.11+
- An LLM endpoint — local [Ollama](https://ollama.com) or a cloud provider API key
- Linux (tested on Ubuntu 24.04 and Rocky Linux 9)

---

## Install

```bash
git clone https://github.com/benwold-lgtm/bAIsh.git
cd bAIsh
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

> **pipx** users (recommended for CLI tools):
> ```bash
> pipx install git+https://github.com/benwold-lgtm/bAIsh.git
> ```
> This puts a `baish` command on your PATH — use it anywhere you see
> `python3 -m baish` below.

---

## Configure

Copy the example config and edit it for your setup:

```bash
mkdir -p ~/.config/baish
cp config.example.toml ~/.config/baish/config.toml
$EDITOR ~/.config/baish/config.toml
```

The only required section is `[llm]`. The defaults in `config.example.toml` point at a local Ollama instance — change the endpoint and model to match what you have.

### Minimal config (local Ollama)

```toml
[llm]
endpoint = "http://localhost:11434/v1"
model    = "qwen2.5-coder:32b"
api_key  = "ollama"
```

### Remote GPU / other providers

See [config.example.toml](config.example.toml) for ready-to-uncomment examples:
Ollama remote, OpenAI, Anthropic, Groq, Together.ai, Mistral, Azure OpenAI.

---

## Usage

### Interactive shell

```bash
source venv/bin/activate
python3 -m baish
```

The prompt looks like a normal shell. Type plain English or normal shell commands — bAIsh detects which is which.

```
(AI) user@host:~$ show me what's eating disk space under /var
(AI) user@host:~$ ls -lh /var/log          # direct commands pass through as-is
(AI) user@host:~$ exit
```

### One-shot mode

```bash
python3 -m baish "what processes are using the most memory?"
```

---

## How it works

1. **NL detection** — bAIsh checks if input looks like natural language or a shell command. Shell commands pass through directly. Natural language goes to the agent.

2. **Agentic loop** — the LLM is given four tools and loops until it has a complete answer:
   - `run_command` — runs a shell command on the local machine
   - `read_file` — reads a file (configs, logs, manifests)
   - `search_web` — searches the web for error strings, docs, known issues
   - `ssh_command` — executes commands on remote nodes via SSH

3. **Safety gates** — commands matching dangerous patterns (`rm -rf`, `mkfs`, `DROP TABLE`, etc.) are shown to the user for explicit confirmation before running. Read-only diagnostics run automatically.

4. **Context** — at startup, bAIsh captures OS, kernel, hostname, memory, disk, load, user, groups, sudo capability, and current working directory. This is included in the system prompt so the LLM always knows where it is.

---

## Remote SSH Access

Query remote nodes using the `@hostname` syntax. bAIsh will SSH into the host and execute diagnostics, then report back.

```bash
(AI) user@local-machine:~$ @gpu-node what's consuming the most CPU?
  $ user@gpu-node: ps aux --sort=-%cpu | head -n 5

The process consuming the most CPU is:
- nvidia-smi (4.2% CPU) — GPU monitoring daemon
```

### Setup

bAIsh uses SSH key-based authentication (secure and automation-friendly). Ensure your SSH key is set up:

```bash
ssh-copy-id -i ~/.ssh/id_ed25519 user@gpu-node
```

### Configuration (optional)

Pre-configure remote hosts in your config for shorthand access:

```toml
[ssh]
timeout_minutes = 5

[ssh.hosts]
gpu-node = { host = "remote-gpu.example.com", user = "user", key = "~/.ssh/id_ed25519" }
api-server = { host = "api.example.com", user = "deploy" }
```

Then use:
```bash
(AI) user@local-machine:~$ @gpu-node show me the disk usage
(AI) user@local-machine:~$ @api-server is the API service running?
```

Without pre-configuration, you'll be prompted for a username interactively.

For detailed SSH setup, configuration, and troubleshooting, see [SSH.md](SSH.md).

---

## Web search

Web search works out of the box via **DuckDuckGo** — no API key needed.

For higher-quality results or higher query volume, add a [Brave Search API](https://brave.com/search/api/) key to your config (free tier: 2,000 queries/month). When a Brave key is present, bAIsh uses Brave instead of DuckDuckGo automatically.

```toml
[search]
api_key = "BSA..."   # omit or leave blank to use DuckDuckGo
```

---

## Safety

- Runs as the current user — no privilege escalation
- Every command is visible before it runs (`$ command` printed to terminal)
- Dangerous operations require explicit `[y]` confirmation, with a plain-language reason for *why* the command is flagged (e.g. “Recursive or forced delete — can permanently erase files and folders”)
- All inputs and agent actions are logged to `~/.baish_audit.log` (prompt history lives in `~/.baish_history`); both files are created private (0600)
- The LLM is instructed not to exceed the user's permission level

Detection targets the operation regardless of flag spelling (`rm -rf`, `rm --recursive --force`, …). Add your own rules with `extra_dangerous_patterns` in `config.toml` — they’re appended to the built-ins, never replacing them. See [config.example.toml](config.example.toml).

---

## Project structure

```
bAIsh/
├── baish/
│   ├── __main__.py     # CLI entry point (one-shot and interactive modes)
│   ├── shell.py        # REPL loop, NL detection, prompt_toolkit session
│   ├── agent.py        # Agentic tool-use loop, tool schemas
│   ├── tools.py        # run_command, read_file, search_web, ssh_command implementations
│   ├── llm.py          # LLM client — OpenAI-compat + Anthropic adapters
│   ├── context.py      # System context gathering, system prompt builder
│   ├── config.py       # Config loader (~/.config/baish/config.toml)
│   └── safety.py       # Dangerous command pattern matching
├── config.example.toml # Annotated config with all provider examples
├── SSH.md              # Detailed SSH remote access guide
└── requirements.txt
```

---

## License

MIT + Commons Clause. You can use bAIsh freely for personal and commercial purposes, but you can't resell it as-is. See [LICENSE](LICENSE) for details.
