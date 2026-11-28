"""Bounded latest-turn checkpoints for delete and regeneration transactions."""

from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..config import settings
from ..services.world_tracking import restore_story_runtime
from .chat_history import read_chat_history, set_archive_messages_active
from .state import restore_world_snapshot


CHECKPOINT_VERSION = 1
SNAPSHOT_FILES = (
    "soul.md",
    "long_term.md",
    "long_term_store.json",
    "memory_runtime.json",
    "conversation_summary.md",
)


class TurnRevisionError(RuntimeError):
    pass


def checkpoint_path(character: str) -> Path:
    return settings.get_memory_dir(character) / "latest_turn_checkpoint.json"


def _content_hash(content: str | None) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def _read_optional(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8") if path.exists() else None
    except OSError as exc:
        raise TurnRevisionError(f"无法读取回合检查点文件：{path.name}") from exc


def _snapshot_files(character: str) -> dict[str, str | None]:
    memory_dir = settings.get_memory_dir(character)
    return {name: _read_optional(memory_dir / name) for name in SNAPSHOT_FILES}


def capture_turn_checkpoint(
    character: str,
    turn_id: str,
    user_text: str,
    *,
    world_before: dict[str, Any],
    story_before: dict[str, Any],
) -> dict[str, Any]:
    """Capture a bounded pre-turn snapshot in memory; persistence waits for commit."""
    files = _snapshot_files(character)
    return {
        "version": CHECKPOINT_VERSION,
        "character": character,
        "turn_id": str(turn_id),
        "user_text": str(user_text),
        "world_before": deepcopy(world_before),
        "story_before": deepcopy(story_before),
        "files_before": files,
        "managed_hashes": {
            "soul.md": [_content_hash(files.get("soul.md"))],
            "long_term.md": [_content_hash(files.get("long_term.md"))],
        },
        "manual_memory_edit": False,
    }


def commit_turn_checkpoint(checkpoint: dict[str, Any], messages: list[dict]) -> dict[str, Any]:
    """Persist the rolling checkpoint only after the authoritative turn commits."""
    value = deepcopy(checkpoint)
    value["message_ids"] = [str(message.get("id") or "") for message in messages]
    if len(value["message_ids"]) != 2 or not all(value["message_ids"]):
        raise TurnRevisionError("最新回合缺少稳定消息 ID")
    path = checkpoint_path(value["character"])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)
    return value


def load_turn_checkpoint(character: str) -> dict[str, Any] | None:
    path = checkpoint_path(character)
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) and value.get("version") == CHECKPOINT_VERSION else None


def write_turn_checkpoint(character: str, checkpoint: dict[str, Any]) -> None:
    value = deepcopy(checkpoint)
    path = checkpoint_path(character)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def invalidate_turn_checkpoint(character: str) -> None:
    path = checkpoint_path(character)
    if path.exists():
        path.unlink()


def mark_manual_memory_edit(character: str) -> None:
    checkpoint = load_turn_checkpoint(character)
    if checkpoint is None:
        return
    checkpoint["manual_memory_edit"] = True
    write_turn_checkpoint(character, checkpoint)


def record_managed_memory_state(character: str, filename: str) -> None:
    if filename not in {"soul.md", "long_term.md"}:
        return
    checkpoint = load_turn_checkpoint(character)
    if checkpoint is None or checkpoint.get("manual_memory_edit"):
        return
    content = _read_optional(settings.get_memory_dir(character) / filename)
    hashes = checkpoint.setdefault("managed_hashes", {}).setdefault(filename, [])
    digest = _content_hash(content)
    if digest not in hashes:
        hashes.append(digest)
        write_turn_checkpoint(character, checkpoint)


def latest_turn_metadata(character: str) -> dict[str, Any] | None:
    checkpoint = load_turn_checkpoint(character)
    if checkpoint is None:
        return None
    message_ids = list(checkpoint.get("message_ids") or [])
    active_ids = {
        str(message.get("id") or "")
        for message in read_chat_history(character, repair=False)
    }
    if len(message_ids) != 2 or not all(message_id in active_ids for message_id in message_ids):
        return None
    latest_text = [
        message for message in read_chat_history(character, repair=False)
        if message.get("type") in (None, "text", "reply")
        and message.get("role") in ("user", "assistant")
    ]
    if len(latest_text) < 2 or [
        str(latest_text[-2].get("id") or ""),
        str(latest_text[-1].get("id") or ""),
    ] != message_ids:
        return None
    return {
        "turn_id": str(checkpoint.get("turn_id") or ""),
        "message_ids": message_ids,
        "user_text": str(checkpoint.get("user_text") or ""),
        "manual_memory_edit": bool(checkpoint.get("manual_memory_edit")),
    }


def latest_turn_revision_state(character: str) -> dict[str, str] | None:
    """Return the minimal authoritative UI contract for the latest revisable turn."""
    metadata = latest_turn_metadata(character)
    if metadata is None:
        return None
    message_ids = metadata["message_ids"]
    return {
        "turn_id": metadata["turn_id"],
        "user_message_id": message_ids[0],
        "assistant_message_id": message_ids[1],
    }


def snapshot_completed_state(character: str) -> dict[str, Any]:
    """Capture current projections so a failed regeneration can reinstate them."""
    from .state import capture_state_snapshot
    from ..services.world_tracking import read_story_runtime

    return {
        "world": capture_state_snapshot(character),
        "story": read_story_runtime(character),
        "files": _snapshot_files(character),
        "checkpoint": load_turn_checkpoint(character),
    }


def _validate_memory_ownership(character: str, checkpoint: dict[str, Any]) -> None:
    if checkpoint.get("manual_memory_edit"):
        raise TurnRevisionError("最新回合后手工修改过 Soul 或长期记忆，不能自动覆盖这些修改。")
    managed = checkpoint.get("managed_hashes") or {}
    for filename in ("soul.md", "long_term.md"):
        current = _read_optional(settings.get_memory_dir(character) / filename)
        if _content_hash(current) not in set(managed.get(filename) or []):
            raise TurnRevisionError(
                f"检测到 {filename} 在回合外被修改，已停止回退以保护手工内容。"
            )


def _restore_files(character: str, files: dict[str, str | None]) -> None:
    memory_dir = settings.get_memory_dir(character)
    memory_dir.mkdir(parents=True, exist_ok=True)
    for filename in SNAPSHOT_FILES:
        path = memory_dir / filename
        content = files.get(filename)
        if content is None:
            if path.exists():
                path.unlink()
            continue
        temporary = path.with_suffix(path.suffix + ".rollback.tmp")
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, path)


def retract_latest_turn(character: str) -> dict[str, Any]:
    """Retract the current latest chat pair and restore its pre-turn projections."""
    checkpoint = load_turn_checkpoint(character)
    metadata = latest_turn_metadata(character)
    if checkpoint is None or metadata is None:
        raise TurnRevisionError("当前最新回复没有可用的事务检查点。")
    _validate_memory_ownership(character, checkpoint)
    turn_id = metadata["turn_id"]
    related_ids = [
        str(message.get("id") or "")
        for message in read_chat_history(character, repair=False)
        if str(message.get("turn_id") or "") == turn_id
    ]
    set_archive_messages_active(
        character,
        related_ids or metadata["message_ids"],
        active=False,
        turn_id=turn_id,
    )
    restore_world_snapshot(character, checkpoint.get("world_before") or {})
    restore_story_runtime(character, checkpoint.get("story_before") or {})
    _restore_files(character, checkpoint.get("files_before") or {})
    return {
        **metadata,
        "related_message_ids": related_ids or metadata["message_ids"],
        "checkpoint": checkpoint,
    }


def reinstate_turn(character: str, retracted: dict[str, Any], completed: dict[str, Any]) -> None:
    """Restore the old latest turn after a failed regeneration attempt."""
    checkpoint = retracted.get("checkpoint") or completed.get("checkpoint")
    turn_id = str(retracted.get("turn_id") or checkpoint.get("turn_id") or "")
    set_archive_messages_active(
        character,
        list(retracted.get("related_message_ids") or retracted.get("message_ids") or []),
        active=True,
        turn_id=turn_id,
    )
    restore_world_snapshot(character, completed.get("world") or {})
    restore_story_runtime(character, completed.get("story") or {})
    _restore_files(character, completed.get("files") or {})
    if checkpoint:
        # The old vector record was explicitly removed. Rewind derived-memory
        # cursors to the old turn's pre-state so archive consumers can rebuild
        # it instead of trusting a cursor whose record no longer exists.
        before_files = checkpoint.get("files_before") or {}
        rewind = {
            **(completed.get("files") or {}),
            "memory_runtime.json": before_files.get("memory_runtime.json"),
            "conversation_summary.md": before_files.get("conversation_summary.md"),
        }
        _restore_files(character, rewind)
        write_turn_checkpoint(character, checkpoint)
