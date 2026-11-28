"""Server-authoritative World tracking policy and per-character story lifecycle."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..config import settings


DEFAULT_WORLD_TRACKING_ENABLED = True
DEFAULT_WORLD_TRACKING_REVISION = 1


def normalize_world_tracking_settings(raw: Any) -> dict[str, Any]:
    profile = raw if isinstance(raw, dict) else {}
    enabled = profile.get("enabled", DEFAULT_WORLD_TRACKING_ENABLED)
    try:
        revision = max(DEFAULT_WORLD_TRACKING_REVISION, int(profile.get("revision") or 1))
    except (TypeError, ValueError):
        revision = DEFAULT_WORLD_TRACKING_REVISION
    return {
        "enabled": enabled if isinstance(enabled, bool) else DEFAULT_WORLD_TRACKING_ENABLED,
        "revision": revision,
    }


def load_world_tracking_settings() -> dict[str, Any]:
    try:
        raw = json.loads(settings.settings_file.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    return normalize_world_tracking_settings(raw.get("world_tracking"))


def get_story_runtime_path(character: str) -> Path:
    return settings.get_memory_dir(character) / "story_runtime.json"


def _derived_story_started(character: str) -> bool:
    from ..core.chat_history import read_chat_history
    from ..core.state import capture_state_snapshot

    if bool(capture_state_snapshot(character).get("initialized")):
        return True
    return any(
        isinstance(message, dict) and message.get("role") == "assistant"
        for message in read_chat_history(character, repair=False)
    )


def read_story_runtime(character: str) -> dict[str, Any]:
    policy = load_world_tracking_settings()
    path = get_story_runtime_path(character)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    started = raw.get("story_started")
    if not isinstance(started, bool):
        started = _derived_story_started(character)
    try:
        revision = max(0, int(raw.get("world_revision") or 0))
    except (TypeError, ValueError):
        revision = 0
    if not path.exists() and started:
        from ..core.state import capture_state_snapshot

        if bool(capture_state_snapshot(character).get("initialized")):
            revision = int(policy["revision"])
    return {
        "story_started": started,
        "world_revision": revision,
    }


def write_story_runtime(character: str, value: dict[str, Any]) -> dict[str, Any]:
    normalized = {
        "story_started": bool(value.get("story_started")),
        "world_revision": max(0, int(value.get("world_revision") or 0)),
    }
    path = get_story_runtime_path(character)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return deepcopy(normalized)


def initialize_story_runtime(character: str) -> dict[str, Any]:
    return write_story_runtime(character, {"story_started": False, "world_revision": 0})


def ensure_story_runtime(character: str) -> dict[str, Any]:
    return write_story_runtime(character, read_story_runtime(character))


def mark_story_started(
    character: str,
    *,
    world_active: bool,
    world_revision: int | None = None,
) -> dict[str, Any]:
    value = read_story_runtime(character)
    value["story_started"] = True
    if world_active:
        value["world_revision"] = int(
            world_revision
            if world_revision is not None
            else load_world_tracking_settings()["revision"]
        )
    return write_story_runtime(character, value)


def restore_story_runtime(character: str, value: dict[str, Any]) -> None:
    write_story_runtime(character, value)


def story_started(character: str) -> bool:
    return bool(read_story_runtime(character)["story_started"])


def world_tracking_state(character: str) -> dict[str, Any]:
    from ..core.state import is_state_initialized

    policy = load_world_tracking_settings()
    runtime = read_story_runtime(character)
    started = bool(runtime["story_started"])
    if not policy["enabled"]:
        status = "paused"
    elif not started:
        status = "uninitialized"
    elif (
        is_state_initialized(character)
        and int(runtime["world_revision"]) == int(policy["revision"])
    ):
        status = "active"
    else:
        status = "awaiting_rebuild"
    return {
        "configured_enabled": bool(policy["enabled"]),
        "status": status,
        "effective": status == "active",
        "revision": int(policy["revision"]),
        "story_started": started,
    }


def prepare_world_tracking_update(previous: Any, enabled: bool) -> dict[str, Any]:
    """Normalize a settings update and invalidate every old World on resume."""
    current = normalize_world_tracking_settings(previous)
    if current["enabled"] and not enabled:
        from ..core.characters import list_characters

        for character in list_characters():
            ensure_story_runtime(character)
    revision = int(current["revision"])
    if not current["enabled"] and enabled:
        revision += 1
    return {"enabled": bool(enabled), "revision": revision}
