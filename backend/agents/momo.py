"""The sole narrative decision maker for a staged role-play turn."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from ..core.characters import get_active
from ..core.compressor import estimate_tokens
from ..core.context import get_character_name, load_identity, load_soul
from ..core.memory_policy import context_settings
from ..models.schemas import AgentOutput
from ..services.llm import is_content_policy_block
from ..tools.agent_tools import momo_response_tool_schema
from ..utils.helpers import read_markdown

logger = logging.getLogger(__name__)
MAX_ACTION_CHARS = 160
MAX_SPEECH_CHARS = 180


def _looks_like_policy_refusal(text: str) -> bool:
    value = str(text or "").strip()
    if is_content_policy_block(value):
        return True
    return bool(re.search(
        r"(?:抱歉|对不起|无法|不能|不可以|拒绝|无法协助).{0,80}"
        r"(?:生成|描述|提供|协助|色情|情色|露骨|性行为|成人|强迫|安全|政策|内容)"
        r"|(?:色情|情色|露骨|性行为|成人|强迫|连续性性描述).{0,80}"
        r"(?:抱歉|对不起|无法|不能|不可以|拒绝|无法协助|需要拒绝)",
        value,
        flags=re.IGNORECASE | re.DOTALL,
    ))


class MomoOutputError(ValueError):
    """A model response that cannot become one immutable narrative decision."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class MomoResponseResult:
    output: AgentOutput
    context_usage: dict[str, Any]


class MomoAgent:
    """Generate action, speech and image intent once from the full context."""

    def __init__(self, llm_client):
        self.llm = llm_client
        self._system_prompts: dict[str, str] = {}

    @property
    def _agent_path(self):
        from ..config import settings
        return settings.agent_file

    def system_prompt(self, character: str | None = None) -> str:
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
                self._system_prompts[cache_key] = f"你是{char}，请提交简短动作和一句核心台词。"
        return self._system_prompts[cache_key]

    def scene_system_prompt(self, character: str | None = None) -> str:
        """Identity/Soul context for the same Momo's pre-reply World decision."""
        char = character or get_active()
        cache_key = f"scene:{char}"
        if cache_key not in self._system_prompts:
            parts = [f"你是{get_character_name(char)}。"]
            for title, content in (
                ("你的身份", load_identity(char)),
                ("你的 Soul（人格决策与关系立场）", load_soul(char)),
            ):
                if content:
                    parts.append(f"## {title}\n\n{content.strip()}")
            self._system_prompts[cache_key] = "\n\n".join(parts)
        return self._system_prompts[cache_key]

    def reload_system_prompt(self, character: str | None = None):
        if character:
            self._system_prompts.pop(f"system:{character}", None)
            self._system_prompts.pop(f"scene:{character}", None)
        else:
            self._system_prompts.clear()

    async def respond(
        self,
        *,
        character: str,
        prompt: str,
        interaction_mode: str = "chat",
        image_generation_enabled: bool = True,
    ) -> MomoResponseResult:
        tool = momo_response_tool_schema(
            image_generation_enabled=image_generation_enabled,
            interaction_mode=interaction_mode,
        )
        messages = [
            {"role": "system", "content": self.system_prompt(character)},
            {"role": "user", "content": prompt},
        ]
        usage = self._measure_context(messages, [tool])
        last_error: MomoOutputError | None = None
        for attempt in range(2):
            request_messages = list(messages)
            if attempt and last_error:
                request_messages.append({
                    "role": "user",
                    "content": (
                        f"# 协议修复\n上次输出无效：{last_error}。"
                        "保持同一角色决定，只调用 turn_respond，并严格提交所需字段。"
                    ),
                })
            message = await self.llm.tool_call(
                messages=request_messages,
                tools=[tool],
                temperature=0.3 if attempt else None,
                max_tokens=1200,
            )
            try:
                output = self._parse_response(
                    message,
                    interaction_mode=interaction_mode,
                    image_generation_enabled=image_generation_enabled,
                )
                return MomoResponseResult(output=output, context_usage=usage)
            except MomoOutputError as exc:
                last_error = exc
                logger.warning("Momo response parse failed (attempt=%s): %s", attempt + 1, exc)
        raise last_error or MomoOutputError("output_format_invalid", "invalid Momo response")

    @staticmethod
    def _measure_context(messages: list[dict], tools: list[dict]) -> dict[str, Any]:
        request_text = json.dumps({"messages": messages, "tools": tools}, ensure_ascii=False)
        cfg = context_settings()
        used_tokens = estimate_tokens(request_text)
        max_tokens = int(cfg["max_tokens"])
        if used_tokens > max_tokens:
            raise MomoOutputError(
                "context_rejected",
                f"estimated context {used_tokens} exceeds configured ceiling {max_tokens}",
            )
        return {
            "used_tokens": used_tokens,
            "max_tokens": max_tokens,
            "ratio": round(used_tokens / max_tokens, 4) if max_tokens else 0.0,
            "compress_at": float(cfg["compress_at"]),
            "compact_to_tokens": int(max_tokens * float(cfg["compress_at"])),
            "estimated": True,
        }

    @staticmethod
    def _parse_response(
        message: dict,
        *,
        interaction_mode: str,
        image_generation_enabled: bool,
    ) -> AgentOutput:
        if not isinstance(message, dict):
            raise MomoOutputError("output_format_invalid", "model message must be an object")
        calls = message.get("tool_calls")
        if not isinstance(calls, list) or len(calls) != 1:
            code = "content_blocked" if _looks_like_policy_refusal(message.get("content")) else "output_format_invalid"
            raise MomoOutputError(code, "model must call turn_respond exactly once")
        function = calls[0].get("function") if isinstance(calls[0], dict) else None
        if not isinstance(function, dict) or function.get("name") != "turn_respond":
            raise MomoOutputError("output_format_invalid", "unexpected response tool")
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError as exc:
                raise MomoOutputError("output_format_invalid", "turn_respond arguments are invalid JSON") from exc
        if not isinstance(arguments, dict):
            raise MomoOutputError("output_format_invalid", "turn_respond arguments must be an object")
        expected = {"action", "speech", "image_intent", "soul_candidate", "persist_context"}
        if set(arguments) != expected:
            raise MomoOutputError("output_format_invalid", "turn_respond fields do not match the contract")
        action = str(arguments.get("action") or "").strip()
        speech_value = arguments.get("speech")
        speech = str(speech_value).strip() if speech_value is not None else None
        action_limit = 360 if (
            interaction_mode.startswith("initial_scene") or interaction_mode == "scene_transition"
        ) else MAX_ACTION_CHARS
        if not action or len(action) > action_limit or "\n" in action:
            raise MomoOutputError("output_format_invalid", "action must be one compact non-empty paragraph")
        speech_optional = interaction_mode == "initial_scene_player_first"
        if (not speech_optional and not speech) or (speech and (len(speech) > MAX_SPEECH_CHARS or "\n" in speech)):
            raise MomoOutputError("output_format_invalid", "speech must be one compact core line")
        image_intent = bool(arguments.get("image_intent"))
        if image_intent and not image_generation_enabled:
            raise MomoOutputError("output_format_invalid", "image_intent must be false while generation is disabled")
        persist_context = bool(arguments.get("persist_context", True))
        if (
            interaction_mode.startswith("initial_scene")
            or interaction_mode == "scene_transition"
        ) and not persist_context:
            raise MomoOutputError(
                "output_format_invalid",
                "scene establishment replies must persist context",
            )
        if not persist_context:
            image_intent = False
        return AgentOutput(
            action=action,
            speech=speech,
            image_intent=image_intent,
            soul_candidate=arguments.get("soul_candidate"),
            persist_context=persist_context,
        )
