"""LLM client — wraps OpenAI-compatible API and Anthropic SDK behind one interface."""

import json
from dataclasses import dataclass, field
from typing import Generator


@dataclass
class ToolCall:
    """Normalized tool call — same shape regardless of which provider produced it."""
    id: str
    name: str
    arguments: str  # raw JSON string


@dataclass
class AgentResponse:
    """Normalized response from query_with_tools."""
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMClient:
    def __init__(self, config: dict):
        llm_cfg = config["llm"]
        self.model = llm_cfg["model"]
        self.provider = llm_cfg.get("provider", "openai_compat")
        # Kept for error messages ("couldn't reach the LLM at ...").
        self.endpoint = "Anthropic API" if self.provider == "anthropic" else llm_cfg.get("endpoint", "")

        if self.provider == "anthropic":
            from anthropic import Anthropic
            self._client = Anthropic(api_key=llm_cfg["api_key"])
        else:
            from openai import OpenAI
            self._client = OpenAI(
                base_url=llm_cfg["endpoint"],
                api_key=llm_cfg["api_key"],
            )

    # ------------------------------------------------------------------
    # Streaming query (simple NL → text, no tools)
    # ------------------------------------------------------------------

    def query(
        self,
        system_prompt: str,
        messages: list[dict],
        stream: bool = True,
    ) -> Generator[str, None, None]:
        if self.provider == "anthropic":
            yield from self._query_anthropic(system_prompt, messages)
        else:
            yield from self._query_openai(system_prompt, messages, stream)

    def _query_openai(
        self, system_prompt: str, messages: list[dict], stream: bool
    ) -> Generator[str, None, None]:
        all_messages = [{"role": "system", "content": system_prompt}] + messages
        response = self._client.chat.completions.create(
            model=self.model,
            messages=all_messages,
            stream=stream,
        )
        if stream:
            for chunk in response:
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta
        else:
            yield response.choices[0].message.content or ""

    def _query_anthropic(
        self, system_prompt: str, messages: list[dict]
    ) -> Generator[str, None, None]:
        with self._client.messages.stream(
            model=self.model,
            max_tokens=4096,
            system=system_prompt,
            messages=messages,
        ) as stream:
            for text in stream.text_stream:
                yield text

    # ------------------------------------------------------------------
    # Tool-use query (agentic loop)
    # ------------------------------------------------------------------

    def query_with_tools(
        self,
        system_prompt: str,
        messages: list[dict],
        tools: list[dict],
    ) -> AgentResponse:
        """Non-streaming query with tool support. Returns a normalized AgentResponse."""
        if self.provider == "anthropic":
            return self._query_with_tools_anthropic(system_prompt, messages, tools)
        return self._query_with_tools_openai(system_prompt, messages, tools)

    def _query_with_tools_openai(
        self, system_prompt: str, messages: list[dict], tools: list[dict]
    ) -> AgentResponse:
        all_messages = [{"role": "system", "content": system_prompt}] + messages
        resp = self._client.chat.completions.create(
            model=self.model,
            messages=all_messages,
            tools=tools,
            tool_choice="auto",
            stream=False,
        )
        msg = resp.choices[0].message

        # Structured tool calls (Ollama ≥ 0.3.0, OpenAI, Groq, etc.)
        if msg.tool_calls:
            tool_calls = [
                ToolCall(id=tc.id, name=tc.function.name, arguments=tc.function.arguments)
                for tc in msg.tool_calls
            ]
            return AgentResponse(content=msg.content, tool_calls=tool_calls)

        # Text-based fallback: model emitted tool call as JSON in content
        # (older Ollama versions that pass tools to the model but don't reformat the output)
        if msg.content:
            fallback = _parse_text_tool_calls(msg.content)
            if fallback:
                return AgentResponse(content=None, tool_calls=fallback)

        return AgentResponse(content=msg.content, tool_calls=[])

    def _query_with_tools_anthropic(
        self, system_prompt: str, messages: list[dict], tools: list[dict]
    ) -> AgentResponse:
        # Convert OpenAI tool schema format → Anthropic format
        anthropic_tools = [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "input_schema": t["function"]["parameters"],
            }
            for t in tools
        ]

        # Anthropic uses a different conversation format for tool results.
        # Convert any OpenAI-format tool messages in history to Anthropic format.
        converted = _convert_messages_for_anthropic(messages)

        resp = self._client.messages.create(
            model=self.model,
            max_tokens=4096,
            system=system_prompt,
            messages=converted,
            tools=anthropic_tools,
        )

        text_parts = [b.text for b in resp.content if hasattr(b, "text")]
        content = "\n".join(text_parts) or None

        tool_calls = []
        for block in resp.content:
            if block.type == "tool_use":
                tool_calls.append(ToolCall(
                    id=block.id,
                    name=block.name,
                    arguments=json.dumps(block.input),
                ))

        return AgentResponse(content=content, tool_calls=tool_calls)


def _parse_text_tool_calls(content: str) -> list[ToolCall]:
    """
    Fallback parser for models that emit tool calls as JSON text rather than
    structured tool_calls in the API response.

    Scans the entire content for JSON objects/arrays so it works whether the
    model returns pure JSON or embeds a tool call inside narrative text.
    """
    text = content.strip()
    if not text:
        return []

    decoder = json.JSONDecoder()
    found: list = []
    i = 0
    while i < len(text):
        if text[i] in ("{", "["):
            try:
                obj, end_idx = decoder.raw_decode(text, i)
                found.append(obj)
                i = end_idx
                continue
            except json.JSONDecodeError:
                pass
        i += 1

    _KNOWN_TOOLS = {"run_command", "read_file", "search_web", "ssh_command"}

    calls: list[ToolCall] = []
    for obj in found:
        items = obj if isinstance(obj, list) else [obj]
        for item in items:
            if not (isinstance(item, dict) and "name" in item and "arguments" in item):
                continue
            if item["name"] not in _KNOWN_TOOLS:
                continue
            calls.append(ToolCall(
                id=f"fallback_{item['name']}_{len(calls)}",
                name=item["name"],
                arguments=json.dumps(item["arguments"]),
            ))
    return calls


def _convert_messages_for_anthropic(messages: list[dict]) -> list[dict]:
    """
    Convert an OpenAI-format conversation (including tool calls and tool results)
    into Anthropic's message format.
    """
    out = []
    for msg in messages:
        role = msg["role"]

        if role == "tool":
            # OpenAI tool result → Anthropic tool_result block inside a user turn
            out.append({
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": msg["tool_call_id"],
                    "content": msg["content"],
                }],
            })

        elif role == "assistant" and msg.get("tool_calls"):
            # OpenAI assistant turn with tool calls → Anthropic content blocks
            content_blocks = []
            if msg.get("content"):
                content_blocks.append({"type": "text", "text": msg["content"]})
            for tc in msg["tool_calls"]:
                content_blocks.append({
                    "type": "tool_use",
                    "id": tc["id"],
                    "name": tc["function"]["name"],
                    "input": json.loads(tc["function"]["arguments"]),
                })
            out.append({"role": "assistant", "content": content_blocks})

        else:
            out.append(msg)

    return out
