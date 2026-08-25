"""Dedicated post-World image prompt direction."""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from typing import Any

from ..config import settings
from ..core.image_job import ImageJob, build_image_job, normalize_image_request
from ..core.wardrobe import empty_wardrobe, wardrobe_agent_view
from ..services.prompt_builder import get_visual_anchor_tags
from ..tools.agent_tools import image_direction_tool_schema

logger = logging.getLogger(__name__)

IMAGE_DIRECTION_MAX_TOKENS = 2048


class ImageDirectionError(RuntimeError):
    """A requested image could not be converted into a safe frozen shot."""


class ImageDirector:
    """Create camera/action/environment only after World has committed."""

    def __init__(self, llm_client):
        self.llm = llm_client
        self._system_prompt: str | None = None

    def system_prompt(self) -> str:
        if self._system_prompt is None:
            files = [
                settings.config_dir / "image_prompting_agent.md",
                settings.config_dir / "skills" / "image_generation" / "SKILL.md",
                settings.config_dir / "knowledge" / "visual_prompting.md",
            ]
            self._system_prompt = "\n\n---\n\n".join(
                path.read_text(encoding="utf-8").strip() for path in files if path.exists()
            )
        return self._system_prompt

    async def create_job(
        self,
        *,
        character: str,
        action: str,
        speech: str | None,
        state_snapshot: dict[str, Any],
    ) -> ImageJob:
        tool = image_direction_tool_schema()
        payload = {
            "fixed_reply": {"action": action, "speech": speech},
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
                    _reply_text(action, speech),
                    render_intent=render_intent,
                    shot=shot,
                    state_snapshot=state_snapshot,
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
    expected = {"render_intent", "camera", "action", "environment"}
    if set(arguments) != expected:
        raise ImageDirectionError("image direction fields do not match the contract")
    return dict(arguments)


def _reply_text(action: str, speech: str | None) -> str:
    return "\n".join(part for part in (
        f"[动作] {action.strip()}",
        f"[台词] {speech.strip()}" if speech and speech.strip() else "",
    ) if part)


def _frozen_world_view(snapshot: dict[str, Any]) -> dict[str, Any]:
    initialized = bool(snapshot.get("initialized"))
    return {
        "version": int(snapshot.get("version") or 0),
        "initialized": initialized,
        "wardrobe": wardrobe_agent_view(snapshot.get("wardrobe") or empty_wardrobe()) if initialized else None,
        "scene": deepcopy(snapshot.get("scene")) if initialized else None,
    }
