"""Agentic loop — runs tool-use iterations until the LLM reaches a conclusion."""

import json

from .tools import run_command, read_file, search_web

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
                "Search the web via Brave Search. Use when you encounter an unfamiliar "
                "error message, need current documentation, or want to check for known "
                "issues. Include exact error strings and version numbers in the query."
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
]


class Agent:
    def __init__(self, llm_client, config: dict):
        self.llm = llm_client
        self._dangerous = config["safety"]["dangerous_patterns"]
        self._search_cfg = config["search"]
        self._confirm_all = config["shell"].get("confirm_all", False)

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
            response = self.llm.query_with_tools(system_prompt, conversation, TOOL_SCHEMAS)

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
                result = self._dispatch(tc.name, tc.arguments)
                conversation.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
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

        return f"Unknown tool: {name}"
