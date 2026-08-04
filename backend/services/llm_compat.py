"""Provider capability policy for OpenAI-compatible tool calling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolCallCapabilities:
    """Request-shaping differences that do not change Momo's tool semantics."""

    tool_choice: str | None = "required"
    reasoning_split: bool = False
    thinking: dict[str, Any] | None = None


def resolve_tool_call_capabilities(profile: dict[str, Any]) -> ToolCallCapabilities:
    """Resolve built-in provider behavior, then apply optional profile overrides."""
    provider = str(profile.get("provider") or "").strip().lower()
    base_url = str(profile.get("base_url") or "").strip().lower()

    if "deepseek" in provider or "deepseek" in base_url:
        # DeepSeek thinking mode rejects tool_choice, while omitted/auto still
        # supports native calls. The returned reasoning_content is replayed by
        # the native assistant message chain.
        capabilities = ToolCallCapabilities(tool_choice=None)
    elif "minimax" in provider or "minimaxi" in base_url or "minimax" in base_url:
        # MiniMax supports required and can expose reasoning separately so the
        # complete assistant message can be replayed on the next tool step.
        capabilities = ToolCallCapabilities(tool_choice="required", reasoning_split=True)
    else:
        capabilities = ToolCallCapabilities()

    overrides = profile.get("tool_calling")
    if not isinstance(overrides, dict):
        return capabilities

    choice_mode = str(overrides.get("tool_choice_mode") or "").strip().lower()
    if choice_mode in {"omit", "none"}:
        tool_choice = None
    elif choice_mode in {"required", "auto"}:
        tool_choice = choice_mode
    else:
        tool_choice = capabilities.tool_choice

    reasoning_split = overrides.get("reasoning_split", capabilities.reasoning_split)
    thinking_mode = str(overrides.get("thinking_mode") or "default").strip().lower()
    thinking = capabilities.thinking
    if thinking_mode in {"enabled", "disabled"}:
        thinking = {"type": thinking_mode}

    return ToolCallCapabilities(
        tool_choice=tool_choice,
        reasoning_split=bool(reasoning_split),
        thinking=thinking,
    )


def shape_tool_call_payload(payload: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """Add only fields supported by the active provider/model capability set."""
    capabilities = resolve_tool_call_capabilities(profile)
    shaped = dict(payload)
    if capabilities.tool_choice is not None:
        shaped["tool_choice"] = capabilities.tool_choice
    if capabilities.reasoning_split:
        shaped["reasoning_split"] = True
    if capabilities.thinking is not None:
        shaped["thinking"] = capabilities.thinking
    return shaped
