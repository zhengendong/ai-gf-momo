"""Memory policy and recall orchestration.

This module keeps the runtime rules for chat context, vector recall, and
turn-based memory condensation in one place so the UI/API can change those
knobs later without touching the agent prompt assembly.
"""

import json
import hashlib
import logging
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import settings
from .chat_history import chat_display_message, read_chat_archive, read_chat_history
from .compressor import estimate_tokens
from .context import load_conversation_summary, load_long_term, save_conversation_summary
from .memory_v3 import filter_recalled_memories, should_recall_vector_memory

if TYPE_CHECKING:
    from .vector_store import VectorStore

logger = logging.getLogger(__name__)

DEFAULT_MEMORY_SETTINGS = {
    "retention_days": 30,
    "long_term_memory_enabled": False,
    "long_term_turns_per_refresh": 15,
    "long_term_max_tokens": 5000,
    "soul_turns_per_refresh": 15,
    "vector_memory_enabled": False,
    "vector_top_k": 5,
    "vector_max_distance": 0.55,
}

BACKGROUND_UPDATE_TARGETS = ("long_term", "soul")

DEFAULT_HISTORY_TURNS_BEFORE_COMPRESSION = 50
DEFAULT_HISTORY_TURNS_TO_KEEP = 20
DEFAULT_CONTEXT_SUMMARY_TOKENS = 4096
VECTOR_WRITE_BATCH_SIZE = 32
MAX_BACKGROUND_EVIDENCE_TOKENS = 12000

_runtime_state_locks: dict[str, threading.RLock] = {}
_runtime_state_locks_guard = threading.Lock()
_vector_cache_guard = threading.Lock()
_vector_stores: dict[str, Any] = {}
_vector_locks: dict[str, threading.RLock] = {}
_settings_cache: tuple[Path, int, dict] | None = None


@dataclass(frozen=True)
class ContextCompressionPlan:
    """Frozen completed-turn slice summarized after the current turn commits."""

    character: str
    old_summary: str
    turns_to_compress: str
    through_fingerprint: str
    expected_cursor_fingerprint: str
    message_count: int
    summary_max_tokens: int


@dataclass(frozen=True)
class BackgroundUpdatePlan:
    """Frozen completed-message slice for one long-term or Soul refresh."""

    character: str
    target: str
    evidence: str
    through_fingerprint: str
    expected_cursor_fingerprint: str
    message_count: int
    bootstrapped: bool


@dataclass(frozen=True)
class VectorBackfillPlan:
    character: str
    records: tuple[dict, ...]
    through_fingerprint: str
    expected_cursor_fingerprint: str
    remaining_turns: int


@dataclass(frozen=True)
class ContextWindow:
    summary: str
    chat_history: str


def _runtime_state_lock(character: str) -> threading.RLock:
    with _runtime_state_locks_guard:
        return _runtime_state_locks.setdefault(character, threading.RLock())


def load_settings_json() -> dict:
    global _settings_cache
    path = settings.settings_file
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        return {}
    with _runtime_state_locks_guard:
        if _settings_cache and _settings_cache[0] == path and _settings_cache[1] == modified:
            return _settings_cache[2]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        result = data if isinstance(data, dict) else {}
        with _runtime_state_locks_guard:
            _settings_cache = (path, modified, result)
        return result
    except Exception:
        return {}


def memory_settings() -> dict:
    raw = load_settings_json().get("memory", {})
    return normalize_memory_settings(raw)


def normalize_memory_settings(raw: dict | None) -> dict:
    """Return the canonical memory/Soul settings, migrating legacy keys at the boundary."""
    raw = dict(raw or {})
    # Existing installations predate the capability switch and must keep their
    # current behaviour. A genuinely new/empty memory config starts disabled.
    if "long_term_memory_enabled" not in raw:
        raw["long_term_memory_enabled"] = bool(raw)
    if "vector_memory_enabled" not in raw and "vector_recall_enabled" in raw:
        raw["vector_memory_enabled"] = raw.get("vector_recall_enabled") is True
    merged = {**DEFAULT_MEMORY_SETTINGS, **raw}
    legacy_interval = int(merged.get("turns_per_condense") or 0)
    if "long_term_turns_per_refresh" not in raw:
        if "long_term_turns_per_condense" in raw:
            merged["long_term_turns_per_refresh"] = int(
                raw.get("long_term_turns_per_condense") or 0
            )
        elif "turns_per_condense" in raw:
            merged["long_term_turns_per_refresh"] = legacy_interval
    if "soul_turns_per_refresh" not in raw:
        if "soul_turns_per_condense" in raw:
            merged["soul_turns_per_refresh"] = int(raw.get("soul_turns_per_condense") or 0)
        elif "turns_per_condense" in raw:
            merged["soul_turns_per_refresh"] = legacy_interval
    merged.pop("soul_turns_per_condense", None)
    merged.pop("long_term_turns_per_condense", None)
    merged.pop("turns_per_condense", None)
    merged.pop("condensation_days", None)
    merged.pop("vector_recall_enabled", None)
    try:
        max_tokens = int(merged.get("long_term_max_tokens") or 5000)
    except (TypeError, ValueError):
        max_tokens = 5000
    merged["long_term_max_tokens"] = min(50000, max(1000, max_tokens))
    merged["long_term_memory_enabled"] = (
        merged.get("long_term_memory_enabled") is True
    )
    merged["vector_memory_enabled"] = merged.get("vector_memory_enabled") is True
    try:
        vector_top_k = int(merged.get("vector_top_k") or 5)
    except (TypeError, ValueError):
        vector_top_k = 5
    merged["vector_top_k"] = min(20, max(1, vector_top_k))
    try:
        raw_vector_distance = merged.get("vector_max_distance")
        vector_max_distance = 0.55 if raw_vector_distance is None else float(raw_vector_distance)
    except (TypeError, ValueError):
        vector_max_distance = 0.55
    merged["vector_max_distance"] = min(2.0, max(0.0, vector_max_distance))
    return merged


def vector_memory_enabled() -> bool:
    """Return the single capability gate shared by every vector-memory entry point."""
    return memory_settings().get("vector_memory_enabled") is True


def long_term_memory_enabled() -> bool:
    """Return whether long-term memory participates in the running system."""
    return memory_settings().get("long_term_memory_enabled") is True


def context_settings() -> dict:
    return normalize_context_settings(load_settings_json().get("context", {}))


def normalize_context_settings(raw: dict | None, *, strict: bool = False) -> dict:
    """Return canonical turn-based context settings.

    The compression policy is expressed only in completed narrative turns.
    Legacy ``max_tokens`` and ``compress_at`` values are intentionally
    discarded at this read boundary.
    """
    raw = dict(raw or {})
    def read_turn_count(key: str, default: int) -> int:
        value = raw.get(key, default)
        if strict and (isinstance(value, bool) or not isinstance(value, int)):
            raise ValueError(f"{key} 必须是整数")
        try:
            return int(value)
        except (TypeError, ValueError):
            if strict:
                raise ValueError(f"{key} 必须是整数") from None
            return default

    trigger = read_turn_count(
        "history_turns_before_compression",
        DEFAULT_HISTORY_TURNS_BEFORE_COMPRESSION,
    )
    keep = read_turn_count("history_turns_to_keep", DEFAULT_HISTORY_TURNS_TO_KEEP)
    if trigger < 2 or keep < 1 or keep >= trigger:
        if strict:
            raise ValueError("压缩触发轮数至少为 2，保留轮数至少为 1 且必须小于触发轮数")
        trigger = DEFAULT_HISTORY_TURNS_BEFORE_COMPRESSION
        keep = DEFAULT_HISTORY_TURNS_TO_KEEP
    return {
        "history_turns_before_compression": trigger,
        "history_turns_to_keep": keep,
    }


def runtime_state_path(character: str) -> Path:
    return settings.get_memory_dir(character) / "memory_runtime.json"


def load_runtime_state(character: str) -> dict:
    path = runtime_state_path(character)
    base = {
        "turns_since_condense": 0,
        "compressed_message_count": 0,
        "long_term_turns_since_condense": 0,
        "soul_turns_since_refresh": 0,
    }
    with _runtime_state_lock(character):
        if not path.exists():
            return base
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            state = {**base, **data}
            legacy_turns = int(state.get("turns_since_condense") or 0)
            if "long_term_turns_since_condense" not in data and legacy_turns:
                state["long_term_turns_since_condense"] = legacy_turns
            if "soul_turns_since_refresh" not in data:
                state["soul_turns_since_refresh"] = int(
                    state.get("soul_turns_since_condense") or legacy_turns or 0
                )
            return state
        except Exception:
            return base


def save_runtime_state(character: str, data: dict):
    path = runtime_state_path(character)
    with _runtime_state_lock(character):
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)


def record_context_usage(character: str, used_tokens: int) -> dict[str, Any]:
    """Persist the latest observed Momo request size for UI display only."""
    usage = {
        "used_tokens": max(0, int(used_tokens)),
        "estimated": True,
    }
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        state["last_context_usage"] = usage
        save_runtime_state(character, state)
    return usage


def bump_turn_and_due_targets(character: str) -> list[str]:
    with _runtime_state_lock(character):
        cfg = memory_settings()
        state = load_runtime_state(character)
        state["last_turn_at"] = datetime.now(timezone.utc).isoformat()
        state["turns_since_condense"] = int(state.get("turns_since_condense") or 0) + 1

        due_targets = []
        for target in BACKGROUND_UPDATE_TARGETS:
            if target == "long_term" and not cfg.get("long_term_memory_enabled", False):
                state[_counter_key(target)] = 0
                state[_in_progress_key(target)] = False
                state["long_term_backfill_needed"] = True
                continue
            interval = int(cfg.get(_interval_key(target)) or 0)
            key = _counter_key(target)
            state[key] = int(state.get(key) or 0) + 1
            if interval <= 0 or state.get(_in_progress_key(target)):
                continue
            if state[key] >= interval:
                state[_event_key(target, "last_trigger")] = "turn_interval"
                state[_event_key(target, "last_started_at")] = state["last_turn_at"]
                state[_in_progress_key(target)] = True
                due_targets.append(target)

        if due_targets:
            state["last_condense_trigger"] = "turn_interval"
            state["last_condense_started_at"] = state["last_turn_at"]
            state["condense_in_progress"] = True
        save_runtime_state(character, state)
        return due_targets


def bump_turn_and_should_condense(character: str) -> bool:
    return bool(bump_turn_and_due_targets(character))


def normalize_condense_target(target: str | None) -> str:
    value = (target or "all").strip()
    if value in ("memory", "long-term", "longterm"):
        return "long_term"
    if value in (*BACKGROUND_UPDATE_TARGETS, "all"):
        return value
    return "all"


def condense_targets_for(target: str | None) -> tuple[str, ...]:
    normalized = normalize_condense_target(target)
    if normalized == "all":
        return BACKGROUND_UPDATE_TARGETS
    return (normalized,)


def reset_condense_counter(character: str, trigger: str = "manual", target: str = "all"):
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        now = datetime.now(timezone.utc).isoformat()
        for item in condense_targets_for(target):
            state[_counter_key(item)] = 0
            state[_event_key(item, "last_trigger")] = trigger
            state[_event_key(item, "last_at")] = now
            state[_in_progress_key(item)] = False
            state.pop(_event_key(item, "last_error"), None)
        if target in ("all", None):
            state["turns_since_condense"] = 0
        state["last_condense_trigger"] = trigger
        state["last_condense_at"] = now
        state["condense_in_progress"] = any(
            state.get(_in_progress_key(item)) for item in BACKGROUND_UPDATE_TARGETS
        )
        state.pop("last_condense_error", None)
        save_runtime_state(character, state)


def mark_condense_failed(character: str, trigger: str = "manual", error: str = "", target: str = "all"):
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        now = datetime.now(timezone.utc).isoformat()
        for item in condense_targets_for(target):
            state[_event_key(item, "last_trigger")] = trigger
            state[_event_key(item, "last_failed_at")] = now
            state[_in_progress_key(item)] = False
            if error:
                state[_event_key(item, "last_error")] = error[:500]
        state["last_condense_trigger"] = trigger
        state["last_condense_failed_at"] = now
        state["condense_in_progress"] = any(
            state.get(_in_progress_key(item)) for item in BACKGROUND_UPDATE_TARGETS
        )
        if error:
            state["last_condense_error"] = error[:500]
        save_runtime_state(character, state)


def clear_in_progress_flags(character: str, target: str = "all") -> None:
    """Force-clear background update in-progress flags without touching counters.

    A cancelled or crashed refresh task can leave its in-progress flag set, which
    silently blocks every future auto refresh while manual refreshes still work.
    This is used both on startup (recovery) and in a finally block so a cancelled
    run can never leave auto-refresh stuck.
    """
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        changed = False
        for item in condense_targets_for(target):
            key = _in_progress_key(item)
            if state.get(key):
                state[key] = False
                changed = True
        expected = any(
            state.get(_in_progress_key(item)) for item in BACKGROUND_UPDATE_TARGETS
        )
        if state.get("condense_in_progress") != expected:
            state["condense_in_progress"] = expected
            changed = True
        if changed:
            save_runtime_state(character, state)


def _interval_key(target: str) -> str:
    return "soul_turns_per_refresh" if target == "soul" else "long_term_turns_per_refresh"


def _counter_key(target: str) -> str:
    return "soul_turns_since_refresh" if target == "soul" else "long_term_turns_since_condense"


def _in_progress_key(target: str) -> str:
    return "soul_refresh_in_progress" if target == "soul" else "long_term_condense_in_progress"


def _event_key(target: str, suffix: str) -> str:
    prefix = "soul_refresh" if target == "soul" else "long_term_condense"
    return f"{prefix}_{suffix}"


def vector_store(character: str) -> "VectorStore":
    """Return one process-local Chroma wrapper per character directory."""
    if not vector_memory_enabled():
        raise RuntimeError("vector memory is disabled")
    from .vector_store import VectorStore

    directory = settings.get_vector_dir(character)
    with _vector_cache_guard:
        store = _vector_stores.get(character)
        if store is None or store._persist_directory != directory:
            store = VectorStore(directory)
            _vector_stores[character] = store
        _vector_locks.setdefault(character, threading.RLock())
    _apply_pending_vector_deletions(character, store)
    return store


def _apply_pending_vector_deletions(character: str, store: "VectorStore") -> bool:
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        pending = list(dict.fromkeys(
            str(value).strip()
            for value in state.get("pending_vector_deletions") or []
            if str(value).strip()
        ))
    if not pending:
        return True
    if not store.delete(pending):
        return False
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        current = [
            str(value).strip()
            for value in state.get("pending_vector_deletions") or []
            if str(value).strip()
        ]
        state["pending_vector_deletions"] = [value for value in current if value not in pending]
        save_runtime_state(character, state)
    return True


def clear_vector_store_cache(character: str | None = None):
    """Drop wrappers before a character vector directory is reset or deleted."""
    if character is not None:
        lock = _vector_lock(character)
        with lock:
            with _vector_cache_guard:
                _vector_stores.pop(character, None)
                _vector_locks.pop(character, None)
        return
    with _vector_cache_guard:
        _vector_stores.clear()
        _vector_locks.clear()


def _vector_lock(character: str) -> threading.RLock:
    with _vector_cache_guard:
        return _vector_locks.setdefault(character, threading.RLock())


def _vector_record(
    character: str,
    user_text: str,
    assistant_text: str,
    *,
    record_id: str | None = None,
    date: str | None = None,
) -> dict | None:
    if not user_text.strip() and not assistant_text.strip():
        return None
    today = date or datetime.now().date().isoformat()
    return {
        "id": record_id,
        "document": f"用户：{user_text.strip()}\n角色：{assistant_text.strip()}",
        "metadata": {
            "source": "chat_history",
            "date": today,
            "type": "dialogue_turn",
            "importance": 1,
            "character": character,
            "tags": ["chat"],
        },
    }


def recall_vector_context(character: str, user_message: str) -> str:
    """Return formatted vector recall only when the user asks for old details."""
    cfg = memory_settings()
    if not cfg.get("vector_memory_enabled", False):
        return ""
    if not should_recall_vector_memory(user_message):
        return ""
    if _long_term_likely_answers(character, user_message):
        return ""

    top_k = int(cfg.get("vector_top_k") or 5)
    max_distance = float(cfg.get("vector_max_distance") or 0.55)
    with _vector_lock(character):
        persisted = vector_store(character).query(user_message, top_k=top_k)
    items = filter_recalled_memories(persisted, max_distance=max_distance)[:top_k]
    if not items:
        return ""

    lines = []
    for item in items:
        meta = item.get("metadata") or {}
        date = meta.get("date") or "unknown-date"
        distance = item.get("distance")
        suffix = f" distance={distance:.3f}" if isinstance(distance, (int, float)) else ""
        lines.append(f"- [{date}{suffix}] {item.get('content', '').strip()}")
    return "\n".join(lines)


def _long_term_likely_answers(character: str, user_message: str) -> bool:
    if not long_term_memory_enabled():
        return False
    long_term = load_long_term(character)
    if not long_term.strip():
        return False
    keywords = _keywords(user_message)
    if not keywords:
        return False
    hits = sum(1 for word in keywords if word in long_term)
    return hits >= min(2, len(keywords))


def _keywords(text: str) -> list[str]:
    cleaned = re.sub(
        r"(还记得|记得|之前|以前|上次|那天|昨天|前天|吗|么|呢|什么|哪个|哪些|怎么|是不是)",
        " ",
        text or "",
    )
    words = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9_]{3,}", cleaned)
    return [w for w in words if len(w.strip()) >= 2][:8]


def format_chat_messages(messages: list[dict], char_name: str, user_label: str) -> str:
    lines = []
    for msg in messages:
        if msg.get("type") not in (None, "text", "reply"):
            continue
        content = (chat_display_message(msg).get("content") or "").strip()
        if not content:
            continue
        if msg.get("role") == "user":
            lines.append(f"{user_label}: {content}")
        elif msg.get("role") == "assistant":
            lines.append(f"{char_name}: {content}")
    return "\n".join(lines)


def _message_fingerprint(message: dict) -> str:
    payload = "\x1f".join((
        str(message.get("id") or ""),
        str(message.get("role") or ""),
        str(message.get("content") or ""),
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _background_cursor_key(target: str) -> str:
    return (
        "soul_refreshed_through_fingerprint"
        if target == "soul"
        else "long_term_refreshed_through_fingerprint"
    )


def _completed_text_messages(character: str) -> list[dict]:
    return [
        message
        for message in read_chat_archive(character)
        if message.get("type") in (None, "text", "reply")
        and message.get("role") in ("user", "assistant")
        and message.get("completed", True)
        and (message.get("content") or "").strip()
    ]


def _format_background_evidence(messages: list[dict]) -> str:
    blocks = []
    for message in messages:
        role = "用户" if message.get("role") == "user" else "角色"
        blocks.append(f"### {role}\n{str(message.get('content') or '').strip()}")
    return "\n\n".join(blocks)


def _bounded_evidence(messages: list[dict], *, newest_first: bool) -> list[dict]:
    """Select a token-bounded slice without exposing technical time metadata."""
    if not messages:
        return []
    selected = []
    used_tokens = 0
    source = reversed(messages) if newest_first else iter(messages)
    for message in source:
        token_count = estimate_tokens(_format_background_evidence([message])) + 1
        if selected and used_tokens + token_count > MAX_BACKGROUND_EVIDENCE_TOKENS:
            break
        selected.append(message)
        used_tokens += token_count
    if newest_first:
        selected.reverse()
    return selected


def prepare_background_update(character: str, target: str) -> BackgroundUpdatePlan | None:
    """Freeze messages not yet reviewed by the requested background updater.

    Existing roles have no cursor from the former day-window mechanism. Their
    first refresh bootstraps from a bounded recent tail, then anchors at the
    latest reviewed message. Subsequent refreshes are strictly incremental.
    """
    normalized = normalize_condense_target(target)
    if normalized not in BACKGROUND_UPDATE_TARGETS:
        raise ValueError(f"Unsupported background update target: {target}")
    if normalized == "long_term" and not long_term_memory_enabled():
        return None

    messages = _completed_text_messages(character)
    if not messages:
        return None

    state = load_runtime_state(character)
    cursor_key = _background_cursor_key(normalized)
    cursor = str(state.get(cursor_key) or "")
    start = 0
    if cursor:
        for index, message in enumerate(messages):
            if _message_fingerprint(message) == cursor:
                start = index + 1
                break

    pending = messages[start:]
    if not pending:
        return None

    # Missing cursors are a one-time migration case. Use the newest bounded
    # tail so an existing role is reconciled against its current relationship,
    # rather than replaying an arbitrarily large legacy log.
    bootstrapped = not cursor
    selected = _bounded_evidence(
        pending,
        newest_first=bootstrapped and normalized == "soul",
    )
    if not selected:
        return None
    evidence = _format_background_evidence(selected)
    return BackgroundUpdatePlan(
        character=character,
        target=normalized,
        evidence=evidence,
        through_fingerprint=_message_fingerprint(selected[-1]),
        expected_cursor_fingerprint=cursor,
        message_count=len(selected),
        bootstrapped=bootstrapped,
    )


def long_term_backfill_needed(character: str) -> bool:
    return load_runtime_state(character).get("long_term_backfill_needed") is True


def mark_long_term_backfill_complete(character: str) -> None:
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        state["long_term_backfill_needed"] = False
        save_runtime_state(character, state)


def prepare_vector_backfill(character: str) -> VectorBackfillPlan | None:
    """Prepare the next idempotent vector batch after its durable cursor."""
    if not vector_memory_enabled():
        return None
    messages = _completed_text_messages(character)
    if not messages:
        return None
    state = load_runtime_state(character)
    cursor = str(state.get("vector_indexed_through_fingerprint") or "")
    start = 0
    if cursor:
        for index, message in enumerate(messages):
            if _message_fingerprint(message) == cursor:
                start = index + 1
                break
    pending = messages[start:]
    if not pending:
        return None

    turns: list[dict] = []
    user_parts: list[str] = []
    for message in pending:
        if message.get("role") == "user":
            user_parts.append(str(message.get("content") or "").strip())
            continue
        if message.get("role") != "assistant":
            continue
        assistant_text = str(message.get("content") or "").strip()
        user_text = "\n".join(part for part in user_parts if part)
        user_parts = []
        stored_turn_id = str(message.get("turn_id") or "").strip()
        turn_payload = "\x1f".join((
            user_text,
            assistant_text,
            _message_fingerprint(message),
        ))
        turn_id = (
            "turn_" + stored_turn_id
            if stored_turn_id
            else "turn_" + hashlib.sha256(turn_payload.encode("utf-8")).hexdigest()
        )
        timestamp = str(message.get("timestamp") or "")
        record = _vector_record(
            character,
            user_text,
            assistant_text,
            record_id=turn_id,
            date=timestamp[:10] if len(timestamp) >= 10 else None,
        )
        if record:
            turns.append({
                "record": record,
                "through_fingerprint": _message_fingerprint(message),
            })
    if not turns:
        return None
    batch = turns[:VECTOR_WRITE_BATCH_SIZE]
    return VectorBackfillPlan(
        character=character,
        records=tuple(item["record"] for item in batch),
        through_fingerprint=batch[-1]["through_fingerprint"],
        expected_cursor_fingerprint=cursor,
        remaining_turns=max(0, len(turns) - len(batch)),
    )


def initialize_vector_cursor_for_existing_index(character: str) -> bool:
    """Anchor legacy random-ID indexes once so rollout does not duplicate them."""
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        if "vector_indexed_through_fingerprint" in state:
            return False
        sqlite_path = settings.get_vector_dir(character) / "chroma.sqlite3"
        if not sqlite_path.exists() or sqlite_path.stat().st_size <= 0:
            return False
        assistants = [
            message for message in _completed_text_messages(character)
            if message.get("role") == "assistant"
        ]
        state["vector_indexed_through_fingerprint"] = (
            _message_fingerprint(assistants[-1]) if assistants else ""
        )
        state["vector_cursor_migrated_from_legacy_index"] = True
        save_runtime_state(character, state)
        return True


def apply_vector_backfill(plan: VectorBackfillPlan) -> bool:
    """Upsert one batch, then atomically advance its archive cursor."""
    if not vector_memory_enabled():
        return False
    records = list(plan.records)
    if not records:
        return False
    store = vector_store(plan.character)
    written = store.upsert(
        [item["document"] for item in records],
        [item["metadata"] for item in records],
        [item["id"] for item in records],
    )
    if not written:
        return False
    from .vector_store import MAX_VECTORS

    cfg = memory_settings()
    store.cleanup_old(
        max_count=MAX_VECTORS,
        retention_days=int(cfg.get("retention_days") or 0),
    )
    with _runtime_state_lock(plan.character):
        state = load_runtime_state(plan.character)
        if str(state.get("vector_indexed_through_fingerprint") or "") != (
            plan.expected_cursor_fingerprint
        ):
            return False
        state["vector_indexed_through_fingerprint"] = plan.through_fingerprint
        state["vector_backfill_remaining_turns"] = plan.remaining_turns
        save_runtime_state(plan.character, state)
    return True


def retract_turn_vector(character: str, turn_id: str) -> bool:
    """Delete now when enabled, or durably defer until the next enabled access."""
    target = str(turn_id or "").strip()
    if not target:
        return True
    record_id = "turn_" + target
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        pending = list(state.get("pending_vector_deletions") or [])
        if record_id not in pending:
            pending.append(record_id)
        state["pending_vector_deletions"] = pending
        save_runtime_state(character, state)
    if not vector_memory_enabled():
        return True
    return _apply_pending_vector_deletions(character, vector_store(character))


def commit_background_update(plan: BackgroundUpdatePlan) -> bool:
    """Advance one updater's cursor only if its frozen source is still valid."""
    character = plan.character
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        cursor_key = _background_cursor_key(plan.target)
        if str(state.get(cursor_key) or "") != plan.expected_cursor_fingerprint:
            logger.info(
                "Discarded stale %s refresh cursor for %s",
                plan.target,
                character,
            )
            return False

        messages = _completed_text_messages(character)
        through_index = next(
            (
                index
                for index, message in enumerate(messages)
                if _message_fingerprint(message) == plan.through_fingerprint
            ),
            None,
        )
        if through_index is None:
            logger.warning(
                "%s refresh cursor disappeared for %s",
                plan.target,
                character,
            )
            return False

        state[cursor_key] = plan.through_fingerprint
        state[f"{plan.target}_last_refreshed_messages"] = plan.message_count
        state[f"{plan.target}_refresh_bootstrapped"] = plan.bootstrapped
        save_runtime_state(character, state)
        return True


def current_context_summary(character: str, state: dict | None = None) -> str:
    """Prefer the summary stored atomically beside its cursor."""
    current_state = state if state is not None else load_runtime_state(character)
    if "conversation_summary" in current_state:
        return str(current_state.get("conversation_summary") or "")
    return load_conversation_summary(character)


def _uncompressed_start(messages: list[dict], state: dict) -> int:
    cursor = str(state.get("compressed_through_fingerprint") or "")
    if cursor:
        for index, message in enumerate(messages):
            if _message_fingerprint(message) == cursor:
                return index + 1
        # The chat log keeps a bounded tail. If the cursor has fallen out of
        # that tail, every remaining message is newer than the summary.
        return 0
    return min(int(state.get("compressed_message_count") or 0), len(messages))


async def prepare_context_window(
    llm_client,
    character: str,
    char_name: str,
    user_label: str,
    base_prompt: str,
    system_prompt: str,
    all_messages: list[dict] | None = None,
) -> ContextWindow:
    """Return the committed summary plus every still-uncompressed full message."""
    del llm_client, base_prompt, system_prompt

    source_messages = all_messages if all_messages is not None else read_chat_history(character)
    text_messages = [
        message for message in source_messages
        if message.get("type") in (None, "text", "reply")
        and (message.get("content") or "").strip()
        and message.get("role") in ("user", "assistant")
    ]
    state = load_runtime_state(character)
    summary = current_context_summary(character, state)
    start = _uncompressed_start(text_messages, state)
    uncompressed = text_messages[start:]

    return ContextWindow(
        summary=summary,
        chat_history=format_chat_messages(uncompressed, char_name, user_label),
    )


def prepare_context_compression(
    character: str,
    char_name: str,
    user_label: str,
    all_messages: list[dict] | None = None,
) -> ContextCompressionPlan | None:
    """Plan one rolling-summary update after a completed turn is durable."""
    cfg = context_settings()
    source_messages = all_messages if all_messages is not None else read_chat_history(character)
    text_messages = [
        message for message in source_messages
        if message.get("type") in (None, "text", "reply")
        and (message.get("content") or "").strip()
        and message.get("role") in ("user", "assistant")
    ]
    state = load_runtime_state(character)
    start = _uncompressed_start(text_messages, state)
    uncompressed = text_messages[start:]
    completed_boundaries = [
        index for index, message in enumerate(uncompressed)
        if message.get("role") == "assistant"
    ]
    completed_turns = len(completed_boundaries)
    trigger = cfg["history_turns_before_compression"]
    keep = cfg["history_turns_to_keep"]
    if completed_turns < trigger:
        return None

    remove_turns = completed_turns - keep
    if remove_turns <= 0:
        return None
    old_count = completed_boundaries[remove_turns - 1] + 1
    old_messages = uncompressed[:old_count]
    turns = format_chat_messages(old_messages, char_name, user_label)
    if not turns.strip():
        return None
    logger.info(
        "Context compression planned for %s: completed_turns=%s trigger=%s keep=%s remove_turns=%s messages=%s",
        character,
        completed_turns,
        trigger,
        keep,
        remove_turns,
        old_count,
    )
    return ContextCompressionPlan(
        character=character,
        old_summary=current_context_summary(character, state),
        turns_to_compress=turns,
        through_fingerprint=_message_fingerprint(old_messages[-1]),
        expected_cursor_fingerprint=str(state.get("compressed_through_fingerprint") or ""),
        message_count=old_count,
        summary_max_tokens=DEFAULT_CONTEXT_SUMMARY_TOKENS,
    )


def context_turn_progress(
    character: str,
    all_messages: list[dict] | None = None,
) -> dict[str, int]:
    """Return the current uncompressed completed-turn position for the UI."""
    cfg = context_settings()
    source_messages = all_messages if all_messages is not None else read_chat_history(character)
    text_messages = [
        message for message in source_messages
        if message.get("type") in (None, "text", "reply")
        and (message.get("content") or "").strip()
        and message.get("role") in ("user", "assistant")
    ]
    state = load_runtime_state(character)
    uncompressed = text_messages[_uncompressed_start(text_messages, state):]
    completed_turns = sum(
        1 for message in uncompressed if message.get("role") == "assistant"
    )
    trigger_turns = cfg["history_turns_before_compression"]
    keep_turns = cfg["history_turns_to_keep"]
    return {
        "completed_turns": completed_turns,
        "trigger_turns": trigger_turns,
        "keep_turns": keep_turns,
        "remaining_turns": max(0, trigger_turns - completed_turns),
    }


def commit_context_compression(plan: ContextCompressionPlan, new_summary: str) -> bool:
    """Atomically advance the authoritative summary and its history cursor."""
    summary = str(new_summary or "").strip()
    if not summary or summary == plan.old_summary.strip():
        return False

    character = plan.character
    with _runtime_state_lock(character):
        state = load_runtime_state(character)
        if current_context_summary(character, state).strip() != plan.old_summary.strip():
            logger.info("Discarded stale context summary for %s (summary advanced)", character)
            return False
        current_cursor = str(state.get("compressed_through_fingerprint") or "")
        if current_cursor != plan.expected_cursor_fingerprint:
            logger.info("Discarded stale context summary for %s (cursor advanced)", character)
            return False

        through_index = None
        if plan.message_count:
            messages = [
                message for message in read_chat_history(character, repair=False)
                if message.get("type") in (None, "text", "reply")
                and (message.get("content") or "").strip()
                and message.get("role") in ("user", "assistant")
            ]
            through_index = next(
                (
                    index for index, message in enumerate(messages)
                    if _message_fingerprint(message) == plan.through_fingerprint
                ),
                None,
            )
            if through_index is None:
                logger.warning(
                    "Context compression cursor disappeared for %s; summary not committed",
                    character,
                )
                return False

        now = datetime.now(timezone.utc).isoformat()
        state["conversation_summary"] = summary
        if through_index is not None:
            state["compressed_through_fingerprint"] = plan.through_fingerprint
            state["compressed_message_count"] = through_index + 1
        state["last_context_compressed_at"] = now
        state["last_context_compressed_messages"] = plan.message_count
        save_runtime_state(character, state)

    # memory_runtime.json is authoritative and commits summary + cursor in one
    # replace. Markdown remains a readable projection for diagnostics/UI.
    try:
        save_conversation_summary(character, summary + "\n")
    except Exception as exc:
        logger.warning("Conversation summary projection failed for %s: %s", character, exc)
    return True


async def build_context_window(
    llm_client,
    character: str,
    char_name: str,
    user_label: str,
    base_prompt: str,
    system_prompt: str,
    all_messages: list[dict] | None = None,
) -> tuple[str, str]:
    """Compatibility wrapper returning only summary and recent chat."""
    window = await prepare_context_window(
        llm_client,
        character,
        char_name,
        user_label,
        base_prompt,
        system_prompt,
        all_messages=all_messages,
    )
    return window.summary, window.chat_history
