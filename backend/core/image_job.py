"""Immutable image jobs created by the image capability."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Any
from uuid import uuid4


@dataclass(frozen=True)
class ImageJob:
    job_id: str
    character: str
    reply: str
    render_intent: str
    shot: dict[str, Any]
    state_snapshot: dict[str, Any]


def build_image_job(
    character: str,
    reply: str,
    *,
    render_intent: str,
    shot: dict[str, Any],
    state_snapshot: dict[str, Any],
) -> ImageJob:
    """Freeze one validated Skill request and its committed World snapshot."""
    frozen_state = deepcopy(state_snapshot)
    if frozen_state.get("initialized") is False:
        raise ValueError("cannot create an image job from an uninitialized World")
    normalized_shot = normalize_image_request(shot)
    if not compile_shot(normalized_shot):
        raise ValueError("image request did not produce a renderable shot")
    return ImageJob(
        job_id=uuid4().hex,
        character=character,
        reply=str(reply or "").strip(),
        render_intent=str(render_intent or "").strip(),
        shot=deepcopy(normalized_shot),
        state_snapshot=frozen_state,
    )


def compile_shot(shot: dict[str, Any]) -> str:
    """Compile a compact Skill shot; persistent World facts are added later."""
    parts: list[str] = []
    camera = shot.get("camera") or {}
    _extend(parts, camera.get("view"))
    _extend(parts, camera.get("angle"))
    if camera.get("pov"):
        parts.append("pov")

    action = shot.get("action") or {}
    _extend(parts, action.get("tags"))
    action_text = str(action.get("text") or "").strip()
    if action_text:
        parts.append(action_text)

    environment = str(shot.get("environment") or "").strip()
    if environment:
        parts.append(environment)
    return ", ".join(_dedupe(parts))


def normalize_image_request(value: dict[str, Any]) -> dict[str, Any]:
    """Validate image direction arguments without interpreting their story meaning."""
    if not isinstance(value, dict):
        raise ValueError("image direction requires an object")
    camera_value = value.get("camera")
    if not isinstance(camera_value, dict):
        raise ValueError("image direction requires camera")
    view = str(camera_value.get("view") or "").strip()
    if not view:
        raise ValueError("image direction requires camera.view")

    action_value = value.get("action")
    if not isinstance(action_value, dict):
        raise ValueError("image direction requires action")
    tags = _dedupe(_string_list(action_value.get("tags")))
    action_text = _compact_phrase(action_value.get("text"), 25)
    environment = _compact_phrase(value.get("environment"), 18)
    if not environment:
        raise ValueError("image direction requires environment")
    return {
        "camera": {
            "view": view,
            "angle": str(camera_value.get("angle") or "").strip() or None,
            "pov": bool(camera_value.get("pov", False)),
        },
        "action": {"tags": tags, "text": action_text},
        "environment": environment,
    }


def _extend(target: list[str], value: Any):
    if isinstance(value, str):
        target.extend(part.strip() for part in value.split(",") if part.strip())
    elif isinstance(value, list):
        target.extend(str(part).strip() for part in value if str(part).strip())


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = value.lower().replace(" ", "_")
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _string_list(value: Any) -> list[str]:
    values = value if isinstance(value, list) else [value]
    result: list[str] = []
    for raw in values:
        if raw is None:
            continue
        for part in str(raw).split(","):
            item = part.strip()
            if item and item not in result:
                result.append(item)
    return result


def _compact_phrase(value: Any, max_words: int) -> str | None:
    phrase = " ".join(str(value or "").split()).strip()
    if not phrase:
        return None
    phrase = re.split(r"(?<=[.!?])\s+", phrase, maxsplit=1)[0]
    return " ".join(phrase.split()[:max_words])[:240].strip() or None
