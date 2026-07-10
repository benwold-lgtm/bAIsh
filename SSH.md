# bAIsh SSH Remote Node Support

## Overview

bAIsh can now execute commands on remote hosts via SSH and gather information using natural language. Use the `@hostname` syntax to target a specific remote node.

## Basic Usage

```bash
# Query a remote node by hostname or IP
(AI) user@local-machine:~$ @gpu-node what's consuming the most CPU?
(AI) user@local-machine:~$ @api-server show me the top 5 processes by memory

# Uses your local SSH key (~/.ssh/id_ed25519 or ~/.ssh/id_rsa)
# Prompts for username if not pre-configured
```

## Setup

### 1. SSH Key (Recommended)

Ensure you have SSH key-based authentication set up. bAIsh requires public-key authentication for security.

```bash
# Generate a key if needed
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519

# Copy key to remote hosts
ssh-copy-id -i ~/.ssh/id_ed25519 user@gpu-node
ssh-copy-id -i ~/.ssh/id_ed25519 user@api-server
```

### 2. Configure Pre-Known Hosts (Optional)

Add shorthand aliases in `~/.config/baish/config.toml`:

```toml
[ssh.hosts]
# Shorthand "gpu-node" → maps to specific host, user, and key
gpu-node = { host = "gpu.example.com", user = "user", key = "~/.ssh/id_ed25519" }

# Another example with default SSH key
api-server = { host = "api.example.com", user = "deploy" }

# Remote inference server
inference-server = { host = "inference.example.com", user = "mlops", key = "~/.ssh/ml_key" }
```

Then use simple shorthand:

```bash
(AI) user@local-machine:~$ @gpu-node what's the free disk space?
(AI) user@local-machine:~$ @api-server show me recent error logs
```

### 3. Authentication cache

Each command runs over a fresh `ssh` process, but before the first command to a
host bAIsh runs a quick connectivity/auth pre-check. A successful check is
remembered for **5 minutes**, so follow-up commands to the same host skip it.

Adjust this in your config:

```toml
[ssh]
timeout_minutes = 5    # 0 to re-verify before every command
```

### 4. Host-key verification

For home-lab convenience bAIsh defaults to `StrictHostKeyChecking=no` (no
known_hosts check). If any target host is reachable from an untrusted network,
turn verification on — without it SSH cannot detect a machine-in-the-middle:

```toml
[ssh]
strict_host_keys = true   # verify against ~/.ssh/known_hosts
```

With it on, connect to each host once manually (`ssh user@host`) to accept its
key before using it from bAIsh.

## How It Works

1. **Syntax detection**: User enters `@hostname query`
2. **Host lookup**: bAIsh checks pre-configured hosts in `config.toml`
3. **Authentication**: 
   - Uses SSH key if configured
   - Prompts for username if not pre-configured
   - Tries key-based auth (most secure)
4. **Remote execution**: Agent calls `ssh_command` tool with hostname and command
5. **Audit logging**: All SSH attempts logged to `~/.baish_audit.log`

## Security Considerations

- **Key-based auth only**: No password storage or prompts (for automation safety)
- **No privilege escalation**: Runs as the SSH user, respects their permissions
- **Dangerous patterns apply**: Same safety gates (`rm -rf`, `DROP TABLE`, etc.) on remote commands
- **Audit log**: Every SSH attempt is logged with timestamp and command
- **Connection security**: host-key checking is off by default for convenience; set `strict_host_keys = true` (see above) anywhere machine-in-the-middle is a realistic risk

### Recommended: Dedicated SSH Keys

Create separate SSH keys for different remote contexts:

```bash
# Development nodes
ssh-keygen -t ed25519 -f ~/.ssh/baish_dev -C "bAIsh dev key"

# Production access (restrict permissions in config.toml)
ssh-keygen -t ed25519 -f ~/.ssh/baish_prod -C "bAIsh prod key"

# Add to your config:
# [ssh.hosts]
# dev-cluster = { host = "dev.example.com", user = "deploy", key = "~/.ssh/baish_dev" }
# prod-api = { host = "prod.example.com", user = "readonly", key = "~/.ssh/baish_prod" }
```

## Troubleshooting

### "SSH authentication failed"

- Verify your SSH key is in `~/.ssh/id_ed25519` or `~/.ssh/id_rsa` (or configured in `config.toml`)
- Check remote host has your public key in `~/.ssh/authorized_keys`
- Test manually: `ssh user@remote-host "echo test"`

### "User cancelled SSH connection"

You pressed Ctrl+C during username prompt. Try again.

### "Connection timed out"

- Host is unreachable or SSH port is blocked
- Network connectivity issue
- Note: each remote command has a fixed 30-second execution timeout — long-running
  commands should be backgrounded or split up

## Examples

### Check CPU on a remote node

```
(AI) user@local-machine:~$ @gpu-node what's the average CPU usage?

[Execute this query on remote host: gpu-node]

SSH username for gpu-node: user

  $ user@gpu-node: top -bn1

The average CPU usage on gpu-node is around 15%, with:
- User time: 8%
- System time: 7%
- Idle: 85%
- Most CPU-consuming process: nvidia-smi (GPU monitoring)
```

### Compare metrics across nodes

```
(AI) user@local-machine:~$ @gpu-node show me free disk space
(AI) user@local-machine:~$ @api-server show me free disk space

# Both commands execute via SSH and return results for comparison
```

### Monitor a production service

```
(AI) user@local-machine:~$ @api-server is the API service running?

[Execute this query on remote host: api-server]

SSH username for api-server: deploy

  $ deploy@api-server: systemctl status api

The API service is running normally:
- Status: active (running)
- Memory: 256 MB (within limits)
- Uptime: 45 days
- Recent logs: no errors detected
```

## Limitations

- No interactive shell sessions (commands only)
- No port forwarding or socks proxy
- Large command outputs are truncated at 20,000 bytes
- Remote commands have a fixed 30-second execution timeout
- SSH master connection pooling not used (each command over fresh SSH; only the
  auth pre-check result is cached — see "Authentication cache" above)
- No agent-based password caching (keys only)

## Future Enhancements

- SSH ControlMaster for true persistent connections
- Support for `ProxyJump` for bastion hosts
- Key passphrase handling via `ssh-agent`
- Custom SSH config file support
