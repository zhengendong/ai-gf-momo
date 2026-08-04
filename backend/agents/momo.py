"""The single controlling Momo ReAct Agent."""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from ..core.characters import get_active
from ..core.compressor import estimate_tokens
from ..core.context import get_character_name, load_identity, load_soul
from ..core.memory_policy import context_settings
from ..models.schemas import AgentStep, AgentToolCall
from ..services.llm import is_content_policy_block
from ..tools.agent_tools import agent_tool_schemas, internal_tool_name
from ..utils.helpers import read_markdown

logger = logging.getLogger(__name__)


def _looks_like_policy_refusal(text: str) -> bool:
    """Recognize textual model refusals that arrived with HTTP 200."""
    value = str(text or "").strip()
    if is_content_policy_block(value):
        return True
    return bool(re.search(
        r"(?:抱歉|对不起|无法|不能|不可以|拒绝|无法协助).{0,80}"
        r"(?:生成|描述|提供|协助|色情|情色|露骨|性行为|成人|强迫|安全|政策|内容)"
        r"|(?:色情|情色|露骨|性行为|成人|强迫|连续性性描述).{0,80}"
        r"(?:抱歉|对不起|无法|不能|不可以|拒绝|无法协助)",
        value,
        flags=re.IGNORECASE | re.DOTALL,
    ))


class MomoOutputError(ValueError):
    """A model response that cannot be parsed as one Agent tool action."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class MomoTurn:
    """Provider-native message chain owned by one Momo turn."""

    messages: list[dict[str, Any]] = field(default_factory=list)
    context_usage: dict[str, Any] = field(default_factory=dict)


class MomoAgent:
    """Load one character identity and execute bounded ReAct steps."""

    def __init__(self, llm_client):
        self.llm = llm_client
        self._system_prompts: dict[str, str] = {}

    def system_prompt(self, character: str | None = None) -> str:
        """Build the stable protocol, identity, and Soul decision prompt."""
        char = character or get_active()
        cache_key = f"system:{char}"
        if cache_key not in self._system_prompts:
            try:
                base = read_markdown(self._agent_path).replace("{name}", get_character_name(char))
                parts = [base.strip()]
                for title, content in (
                    ("你的身份", load_identity(char)),
                    ("你的 Soul（人格决策与关系立场）", load_soul(char)),
                ):
                    if content:
                        parts.append(f"\n\n## {title}\n\n{content.strip()}")
                self._system_prompts[cache_key] = "\n".join(parts)
            except Exception as exc:
                logger.error("加载 Momo system prompt 失败: %s", exc)
                self._system_prompts[cache_key] = (
                    f"你是{char}。根据上下文自主选择并调用一个已注册工具。"
                )
        return self._system_prompts[cache_key]

    @property
    def _agent_path(self):
        from ..config import settings
        return settings.agent_file

    def reload_system_prompt(self, character: str | None = None):
        """Invalidate cached protocol, identity, or Soul prompts after edits."""
        if character:
            self._system_prompts.pop(f"system:{character}", None)
        else:
            self._system_prompts.clear()

    def begin_turn(self, *, character: str, prompt: str) -> MomoTurn:
        return MomoTurn(messages=[
            {"role": "system", "content": self.system_prompt(character)},
            {"role": "user", "content": prompt},
        ])

    @staticmethod
    def _measure_context(turn: MomoTurn, tools: list[dict]) -> None:
        """Estimate the exact input shape sent in the next Momo tool step."""
        request_text = json.dumps(
            {"messages": turn.messages, "tools": tools},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        cfg = context_settings()
        used_tokens = estimate_tokens(request_text)
        max_tokens = int(cfg["max_tokens"])
        turn.context_usage = {
            "used_tokens": used_tokens,
            "max_tokens": max_tokens,
            "ratio": round(used_tokens / max_tokens, 4) if max_tokens else 0.0,
            "compress_at": float(cfg["compress_at"]),
            "compact_to_tokens": int(max_tokens * float(cfg["compress_at"])),
            "estimated": True,
        }
        if used_tokens > max_tokens:
            raise MomoOutputError(
                "context_rejected",
                f"estimated context {used_tokens} exceeds configured ceiling {max_tokens}",
            )

    @staticmethod
    def observe(turn: MomoTurn, call_id: str, observation: dict[str, Any]) -> None:
        """Append a native tool result for the exact assistant call it answers."""
        turn.messages.append({
            "role": "tool",
            "tool_call_id": call_id,
            "content": json.dumps(observation, ensure_ascii=False),
        })

    async def step(
        self,
        *,
        turn: MomoTurn,
        active_skills: set[str] | None = None,
        initializing: bool = False,
        interaction_mode: str = "chat",
    ) -> AgentStep:
        """Run one ReAct iteration and return exactly one bounded tool call."""
        tools = agent_tool_schemas(
            active_skills,
            initializing=initializing,
            interaction_mode=interaction_mode,
        )
        self._measure_context(turn, tools)
        message = await self.llm.tool_call(messages=turn.messages, tools=tools)
        try:
            step = self._parse_native_step(message)
        except MomoOutputError as first_error:
            logger.warning(
                "Momo tool-call parse failed; retrying without replaying malformed assistant message: %s",
                first_error,
            )
            turn.messages.append({"role": "user", "content": (
                f"# 协议修复\n上次输出无法作为工具调用解析：{first_error}。"
                "重新决定当前同一步，并且只调用一个当前已注册的工具。"
            )})
            self._measure_context(turn, tools)
            message = await self.llm.tool_call(
                messages=turn.messages,
                tools=tools,
                temperature=0.3,
            )
            step = self._parse_native_step(message)
        turn.messages.append(deepcopy(message))
        return step

    def _parse_native_step(self, message: dict) -> AgentStep:
        """Parse exactly one provider-native function call."""
        if not isinstance(message, dict):
            raise MomoOutputError("output_format_invalid", "model message must be an object")
        content = message.get("content")
        calls = message.get("tool_calls")
        if not isinstance(calls, list) or len(calls) != 1:
            code = "content_blocked" if _looks_like_policy_refusal(str(content or "")) else "output_format_invalid"
            raise MomoOutputError(code, "model returned no unambiguous Agent tool call")

        call = calls[0]
        function = call.get("function") if isinstance(call, dict) else None
        if not isinstance(function, dict):
            raise MomoOutputError("output_format_invalid", "tool call requires a function object")
        provider_name = str(function.get("name") or "").strip()
        try:
            tool = internal_tool_name(provider_name)
        except ValueError as exc:
            raise MomoOutputError("output_format_invalid", str(exc)) from exc

        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError as exc:
                raise MomoOutputError("output_format_invalid", "tool arguments are not valid JSON") from exc
        if not isinstance(arguments, dict):
            raise MomoOutputError("output_format_invalid", "tool arguments must be an object")
        call_id = str(call.get("id") or "").strip()
        if not call_id:
            raise MomoOutputError("output_format_invalid", "tool call requires an id")
        return AgentStep(
            tool_call=AgentToolCall(tool=tool, arguments=arguments, call_id=call_id),
        )
