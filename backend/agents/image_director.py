"""Dedicated post-World image prompt direction."""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from typing import Any

from ..config import settings
from ..core.chat_history import chat_display_message, read_chat_history
from ..core.image_job import ImageJob, build_image_job, normalize_image_request
from ..core.wardrobe import empty_wardrobe, wardrobe_agent_view
from ..services.prompt_builder import get_visual_anchor_tags
from ..tools.agent_tools import image_direction_tool_schema

logger = logging.getLogger(__name__)

IMAGE_DIRECTION_MAX_TOKENS = 2048


class ImageDirectionError(RuntimeError):
    """A requested image could not be converted into a safe frozen shot."""


class ImageDirector:
    """Direct camera and visible action only after World has committed."""

    def __init__(self, llm_client):
        self.llm = llm_client
        self._system_prompt: str | None = None

    def system_prompt(self) -> str:
        if self._system_prompt is None:
            self._system_prompt = (
                settings.config_dir / "image_prompting_agent.md"
            ).read_text(encoding="utf-8").strip()
        return self._system_prompt

    async def create_job(
        self,
        *,
        character: str,
        reply: str,
        state_snapshot: dict[str, Any],
        turn_id: str = "",
    ) -> ImageJob:
        tool = image_direction_tool_schema()
        payload = {
            "recent_dialogue": _recent_dialogue(character, max_rounds=5),
            "fixed_reply": reply,
            "frozen_world": _frozen_world_view(state_snapshot),
            "protected_visual_anchor": get_visual_anchor_tags(character),
        }
        last_error: Exception | None = None
        for attempt in range(2):
            request = dict(payload)
            if attempt and last_error:
                request["repair"] = {
                    "error": str(last_error),
                    "instruction": "只修复镜头字段；不能改变回复和冻结 World。",
                }
            try:
                message = await self.llm.tool_call(
                    messages=[
                        {"role": "system", "content": self.system_prompt()},
                        {"role": "user", "content": json.dumps(request, ensure_ascii=False)},
                    ],
                    tools=[tool],
                    temperature=0.2,
                    # Reasoning models may spend a substantial part of the
                    # completion budget before emitting the tool arguments.
                    # Keep this aligned with Momo's safe structured-output
                    # budget so the JSON tool call is not truncated.
                    max_tokens=IMAGE_DIRECTION_MAX_TOKENS,
                )
                arguments = _parse_direction(message)
                render_intent = str(arguments.pop("render_intent") or "").strip()
                shot = normalize_image_request(arguments)
                return build_image_job(
                    character,
                    reply,
                    render_intent=render_intent,
                    shot=shot,
                    state_snapshot=state_snapshot,
                    turn_id=turn_id,
                )
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Image direction failed: character=%s attempt=%s/%s error_type=%s error=%s",
                    character,
                    attempt + 1,
                    2,
                    type(exc).__name__,
                    exc,
                )
        raise ImageDirectionError(str(last_error or "image direction failed"))


def _parse_direction(message: dict) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise ImageDirectionError("model message must be an object")
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or len(calls) != 1:
        raise ImageDirectionError("model must call image_direct exactly once")
    function = calls[0].get("function") if isinstance(calls[0], dict) else None
    if not isinstance(function, dict) or function.get("name") != "image_direct":
        raise ImageDirectionError("unexpected image direction tool")
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        arguments = json.loads(arguments)
    if not isinstance(arguments, dict):
        raise ImageDirectionError("image direction arguments must be an object")
    expected = {"render_intent", "camera", "action"}
    if set(arguments) != expected:
        raise ImageDirectionError("image direction fields do not match the contract")
    return dict(arguments)


def _recent_dialogue(character: str, *, max_rounds: int) -> list[dict[str, Any]]:
    """Return the latest completed dialogue rounds without summarizing their meaning."""
    rounds: list[dict[str, Any]] = []
    pending_user: str | None = None
    for message in read_chat_history(character, repair=False):
        if message.get("completed") is False:
            continue
        role = message.get("role")
        message_type = message.get("type")
        if role == "user" and message_type in (None, "text"):
            content = str(message.get("content") or "").strip()
            pending_user = content or None
            continue
        if role != "assistant" or message_type not in (None, "text", "reply"):
            continue
        content = str(chat_display_message(message).get("content") or "").strip()
        if not content:
            continue
        rounds.append({"user": pending_user, "assistant": content})
        pending_user = None
    return rounds[-max(1, int(max_rounds)):]


def _frozen_world_view(snapshot: dict[str, Any]) -> dict[str, Any]:
    initialized = bool(snapshot.get("initialized"))
    return {
        "version": int(snapshot.get("version") or 0),
        "initialized": initialized,
        "wardrobe": wardrobe_agent_view(snapshot.get("wardrobe") or empty_wardrobe()) if initialized else None,
        "scene": deepcopy(snapshot.get("scene")) if initialized else None,
    }
