"""Build the final image prompt from one frozen World and Image Skill shot."""

from __future__ import annotations

import logging
import re
from typing import Any

from ..core.context import load_character_profile
from ..core.wardrobe import wardrobe_visible_prompt_tags

logger = logging.getLogger(__name__)

QUALITY_TAGS = (
    "masterpiece",
    "best quality",
    "amazing quality",
)
ACTION_TEXT_MAX_WORDS = 25
ENVIRONMENT_TEXT_MAX_WORDS = 18


def get_visual_anchor_tags(character: str) -> dict[str, Any]:
    """Return stable character facts, including legacy profile key migration."""
    profile = load_character_profile(character)
    visual = profile.get("visual_anchor") or {}
    return {
        "gender": str(profile.get("gender") or "").strip().lower(),
        "role_tags": visual.get("role_tags") or profile.get("avatar_role", ""),
        "body_tags": visual.get("body_tags") or profile.get("body_type", ""),
        "appearance_tags": visual.get("appearance_tags") or profile.get("appearance", ""),
    }


def gender_subject_tag(gender: Any) -> str:
    value = str(gender or "").strip().lower()
    if value in {"female", "woman", "girl", "女", "女性"}:
        return "1girl"
    if value in {"male", "man", "boy", "男", "男性"}:
        return "1boy"
    return ""


def apply_character_subject_tag(gender: Any, role_tags: Any) -> list[str]:
    """Place the one canonical character-count tag before stable role tags."""
    subject_tag = gender_subject_tag(gender)
    tags = [tag for tag in expand_prompt_tags(role_tags) if _norm_tag(tag) not in {"1girl", "1boy"}]
    if subject_tag:
        tags.insert(0, subject_tag)
    return _dedupe(tags)


def expand_prompt_tags(value: Any) -> list[str]:
    """Flatten stored weighted groups into plain tags at the data-read boundary."""
    raw_values = value if isinstance(value, list) else [value]
    result: list[str] = []
    for raw_value in raw_values:
        for raw in _split_tags(str(raw_value or "")):
            match = re.fullmatch(r"[\(\[]\s*(.*?)\s*:\s*\d+(?:\.\d+)?\s*[\)\]]", raw)
            members = _split_tags(match.group(1)) if match else [raw]
            result.extend(member.strip() for member in members if member.strip())
    return _dedupe(result)


def build_image_prompt(
    character: str,
    *,
    reply: str | None = None,
    state_snapshot: dict[str, Any],
    shot: dict[str, Any],
) -> str:
    """Combine immutable character/World facts with one validated Skill shot."""
    _ = reply
    if not isinstance(state_snapshot, dict) or state_snapshot.get("initialized") is False:
        raise ValueError("image prompt requires an initialized frozen World")
    wardrobe = state_snapshot.get("wardrobe")
    if not isinstance(wardrobe, dict):
        raise ValueError("image prompt requires a structured frozen wardrobe")
    if not isinstance(shot, dict):
        raise ValueError("image prompt requires a validated shot")

    visual = get_visual_anchor_tags(character)
    camera = shot.get("camera") or {}
    action = shot.get("action") or {}

    fixed = [
        *QUALITY_TAGS,
        *apply_character_subject_tag(visual.get("gender"), visual.get("role_tags")),
        *expand_prompt_tags(visual.get("body_tags")),
        *expand_prompt_tags(visual.get("appearance_tags")),
        *wardrobe_visible_prompt_tags(wardrobe),
    ]
    composition = [
        *expand_prompt_tags(camera.get("view")),
        *expand_prompt_tags(camera.get("angle")),
        *(["pov"] if camera.get("pov") else []),
    ]
    action_units = [
        *expand_prompt_tags(action.get("tags")),
        _compact_phrase(action.get("text"), ACTION_TEXT_MAX_WORDS),
    ]
    scene = state_snapshot.get("scene") if isinstance(state_snapshot.get("scene"), dict) else {}
    environment = [
        *expand_prompt_tags(scene.get("visual_environment")),
        _compact_phrase(shot.get("environment"), ENVIRONMENT_TEXT_MAX_WORDS),
    ]
    units = [
        unit for unit in _dedupe([*fixed, *composition, *action_units, *environment])
        if unit and not _norm_tag(unit).startswith("rating:")
    ]
    prompt = ", ".join(units)
    logger.info("最终图片 prompt 已构建: character=%s units=%s", character, len(units))
    return prompt


def _split_tags(value: str) -> list[str]:
    result: list[str] = []
    current: list[str] = []
    depth = 0
    for char in str(value or ""):
        if char in "([":
            depth += 1
        elif char in ")]" and depth > 0:
            depth -= 1
        if char == "," and depth == 0:
            item = "".join(current).strip()
            if item:
                result.append(item)
            current = []
        else:
            current.append(char)
    item = "".join(current).strip()
    if item:
        result.append(item)
    return result


def _norm_tag(value: Any) -> str:
    return str(value or "").strip().lower().replace(" ", "_")


def _dedupe(values: list[Any]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in values:
        value = str(raw or "").strip()
        key = _norm_tag(value)
        if value and key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _compact_phrase(value: Any, max_words: int) -> str:
    phrase = " ".join(str(value or "").split()).strip().strip("\"'")
    if not phrase:
        return ""
    phrase = re.split(r"(?<=[.!?])\s+", phrase, maxsplit=1)[0]
    return " ".join(phrase.split()[:max_words])[:240].strip()
