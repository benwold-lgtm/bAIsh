"""Agentic loop — runs tool-use iterations until the LLM reaches a conclusion."""

import json

from .tools import run_command, read_file, search_web, ssh_command

MAX_ITERATIONS = 10

# Tool schemas in OpenAI function-calling format.
# Ollama, OpenAI, Groq, Together, and Mistral all accept this format.
# Anthropic uses a different schema — handled separately in llm.py.
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": (
                "Run a shell command and return its stdout+stderr. "
                "Use freely for read-only diagnostics: kubectl get/describe/logs, "
                "systemctl status, journalctl, df, ps, ip, docker ps, etc. "
                "For commands that modify system state, bAIsh will ask the user "
                "to confirm before executing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The exact shell command to run.",
                    }
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": (
                "Read and return the contents of a file. "
                "Use for config files, manifests, logs, or any text file on disk."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute or relative path to the file.",
                    }
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": (
                "Search the web (Brave Search when an API key is configured, DuckDuckGo "
                "otherwise). Use when you encounter an unfamiliar error message, need "
                "current documentation, or want to check for known issues. Include exact "
                "error strings and version numbers in the query."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query — be specific.",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ssh_command",
            "description": (
                "Execute a command on a remote host via SSH. Use this when the user "
                "queries about a remote node or system. Each command runs over a fresh "
                "SSH process; a successful authentication is remembered briefly so "
                "repeated commands to the same host skip the connection pre-check."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "host": {
                        "type": "string",
                        "description": "Hostname, DNS name, or IP address of the remote node.",
                    },
                    "command": {
                        "type": "string",
                        "description": "The shell command to execute on the remote host.",
                    },
                    "user": {
                        "type": "string",
                        "description": "SSH username (optional, will prompt if not provided).",
                    },
                },
                "required": ["host", "command"],
            },
        },
    },
]


class Agent:
    def __init__(self, llm_client, config: dict, audit_log_fn=None):
        self.llm = llm_client
        self._dangerous = config["safety"]["dangerous_patterns"]
        self._search_cfg = config["search"]
        self._confirm_all = config["shell"].get("confirm_all", False)
        self._ssh_cfg = config.get("ssh", {})
        self._ssh_hosts = self._ssh_cfg.get("hosts", {})
        self._audit_log = audit_log_fn

    def run(
        self,
        user_input: str,
        system_prompt: str,
        conversation: list[dict],
    ) -> str:
        """
        Run the agentic tool-use loop.

        Appends messages to `conversation` in place so the caller retains
        full history for follow-up queries.

        Returns the final text response.
        """
        conversation.append({"role": "user", "content": user_input})

        for iteration in range(MAX_ITERATIONS):
            try:
                response = self.llm.query_with_tools(system_prompt, conversation, TOOL_SCHEMAS)
            except Exception as e:
                # The endpoint being down / model missing is the most common
                # first-run failure — explain it instead of dumping a traceback.
                where = getattr(self.llm, "endpoint", None) or "the configured provider"
                msg = (
                    f"\n⚠  Couldn't get a response from the LLM ({type(e).__name__}).\n"
                    f"   Endpoint: {where}   Model: {self.llm.model}\n"
                    f"   {e}\n"
                    f"   Check that your endpoint is running and the model name exists\n"
                    f"   (config: ~/.config/baish/config.toml)."
                )
                print(msg)
                # Drop the user turn we just appended so a retry doesn't
                # leave a dangling message in the history.
                conversation.pop()
                return msg

            # No tool calls → LLM has a final answer
            if not response.tool_calls:
                text = response.content or ""
                print("\n" + text)
                conversation.append({"role": "assistant", "content": text})
                return text

            # Print any reasoning text the LLM emitted before the tool calls
            if response.content:
                print(f"\n{response.content}")

            # Record assistant turn (with tool calls) in conversation
            conversation.append({
                "role": "assistant",
                "content": response.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": tc.arguments,
                        },
                    }
                    for tc in response.tool_calls
                ],
            })

            # Execute each requested tool and feed results back
            for tc in response.tool_calls:
                try:
                    result = self._dispatch(tc.name, tc.arguments)
                    conversation.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result,
                    })
                except Exception as e:
                    error_msg = f"Tool execution error: {e}"
                    print(f"\n⚠  {error_msg}")
                    conversation.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": error_msg,
                    })

        msg = "[Agent stopped — reached maximum iterations without a conclusion.]"
        print(msg)
        return msg

    def _dispatch(self, name: str, arguments_json: str) -> str:
        """Parse tool arguments and call the corresponding tool function."""
        try:
            args = json.loads(arguments_json)
        except json.JSONDecodeError as e:
            return f"Error parsing tool arguments: {e}"

        if name == "run_command":
            output, _ = run_command(args.get("command", ""), self._dangerous, self._confirm_all)
            return output

        if name == "read_file":
            return read_file(args.get("path", ""), self._confirm_all)

        if name == "search_web":
            return search_web(
                args.get("query", ""),
                self._search_cfg.get("api_key", ""),
                self._search_cfg.get("result_count", 5),
                self._search_cfg.get("safe_search", "off"),
            )

        if name == "ssh_command":
            output, _ = ssh_command(
                host=args.get("host", ""),
                command=args.get("command", ""),
                user=args.get("user"),
                ssh_hosts_config=self._ssh_hosts,
                dangerous_patterns=self._dangerous,
                confirm_all=self._confirm_all,
                audit_log_fn=self._audit_log,
                auth_cache_minutes=self._ssh_cfg.get("timeout_minutes"),
                strict_host_keys=self._ssh_cfg.get("strict_host_keys", False),
            )
            return output

        return f"Unknown tool: {name}"
