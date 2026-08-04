"""Deterministic active-memory updates and recoverable long-term archives."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import settings
from .compressor import estimate_tokens

STORE_VERSION = 1
MAX_OPERATIONS = 32
MAX_MERGE_SOURCES = 8
MAX_ENTRY_CHARS = 2400

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


class LongTermMemoryError(ValueError):
    """An invalid or stale MemoryAgent operation batch."""


def _character_lock(character: str) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(character, threading.RLock())


def _memory_dir(character: str) -> Path:
    return settings.get_memory_dir(character)


def _markdown_path(character: str) -> Path:
    return _memory_dir(character) / "long_term.md"


def _store_path(character: str) -> Path:
    return _memory_dir(character) / "long_term_store.json"


def _archive_path(character: str) -> Path:
    return _memory_dir(character) / "long_term_archive.jsonl"


def _changes_path(character: str) -> Path:
    return _memory_dir(character) / "long_term_changes.jsonl"


def _content_hash(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _required_text(value: Any, field: str, *, max_chars: int = MAX_ENTRY_CHARS) -> str:
    if not isinstance(value, str) or not value.strip():
        raise LongTermMemoryError(f"{field} must be a non-empty string")
    text = value.strip()
    if len(text) > max_chars:
        raise LongTermMemoryError(f"{field} is too long")
    return text


def _importance(value: Any, default: int = 3) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise LongTermMemoryError("importance must be an integer from 1 to 5")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise LongTermMemoryError("importance must be an integer from 1 to 5") from exc
    if not 1 <= number <= 5:
        raise LongTermMemoryError("importance must be an integer from 1 to 5")
    return number


def _string_list(value: Any, field: str, *, maximum: int) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > maximum:
        raise LongTermMemoryError(f"{field} must be an array with at most {maximum} items")
    result = []
    for index, item in enumerate(value):
        text = _required_text(item, f"{field}[{index}]", max_chars=160)
        if text not in result:
            result.append(text)
    return result


def _entry_id() -> str:
    return f"memory_{uuid4().hex}"


def _import_entry_id(section: str, text: str, index: int) -> str:
    value = f"{section}\x1f{text}\x1f{index}"
    return f"memory_{hashlib.sha256(value.encode('utf-8')).hexdigest()[:24]}"


def _new_entry(
    *,
    text: str,
    section: str = "",
    importance: int = 3,
    protected: bool = False,
    source_fingerprints: list[str] | None = None,
    merged_from: list[str] | None = None,
    entry_id: str | None = None,
) -> dict[str, Any]:
    return {
        "id": entry_id or _entry_id(),
        "section": str(section or "").strip()[:80],
        "text": text.strip(),
        "importance": importance,
        "protected": bool(protected or importance >= 5),
        "source_fingerprints": list(source_fingerprints or []),
        "merged_from": list(merged_from or []),
    }


def parse_long_term_markdown(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Import existing heading/bullet Markdown without writing migration files."""
    title = ""
    section = ""
    entries: list[dict[str, Any]] = []
    current_entry: dict[str, Any] | None = None
    placeholders = {"（暂无）", "（空）", "（随对话自然生长）"}

    for raw_line in str(text or "").splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("# ") and not stripped.startswith("## "):
            title = stripped
            continue
        if stripped.startswith("## "):
            section = stripped[3:].strip()
            current_entry = None
            continue
        bullet = re.match(r"^\s*(?:[-*]|\d+[.)])\s+(.+)$", line)
        if bullet:
            content = bullet.group(1).strip()
            if content and content not in placeholders:
                current_entry = _new_entry(
                    text=content,
                    section=section,
                    entry_id=_import_entry_id(section, content, len(entries)),
                )
                entries.append(current_entry)
            continue
        if stripped in placeholders:
            continue
        if current_entry is not None and line[:1].isspace():
            current_entry["text"] += f"\n{stripped}"
        else:
            current_entry = _new_entry(
                text=stripped,
                section=section,
                entry_id=_import_entry_id(section, stripped, len(entries)),
            )
            entries.append(current_entry)
    return title, entries


def render_long_term_markdown(title: str, entries: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    if title.strip():
        lines.append(title.strip())

    sections: list[str] = []
    for entry in entries:
        section = str(entry.get("section") or "").strip()
        if section not in sections:
            sections.append(section)

    for section in sections:
        section_entries = [
            entry for entry in entries
            if str(entry.get("section") or "").strip() == section
        ]
        if not section_entries:
            continue
        if lines:
            lines.append("")
        if section:
            lines.append(f"## {section}")
        for entry in section_entries:
            parts = str(entry.get("text") or "").strip().splitlines()
            if not parts:
                continue
            lines.append(f"- {parts[0]}")
            lines.extend(f"  {part}" for part in parts[1:])
    return "\n".join(lines).strip() + ("\n" if lines else "")


def _read_store(character: str) -> dict[str, Any] | None:
    path = _store_path(character)
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if (
        not isinstance(value, dict)
        or value.get("version") != STORE_VERSION
        or not isinstance(value.get("entries"), list)
    ):
        return None
    return value


def load_long_term_snapshot(character: str) -> dict[str, Any]:
    """Load structured active memory, importing manual Markdown edits in memory."""
    with _character_lock(character):
        markdown_path = _markdown_path(character)
        markdown = markdown_path.read_text(encoding="utf-8") if markdown_path.exists() else ""
        projection_hash = _content_hash(markdown)
        store = _read_store(character)
        if store and store.get("projection_hash") == projection_hash:
            title = str(store.get("title") or "")
            entries = deepcopy(store.get("entries") or [])
            revision = int(store.get("revision") or 0)
        else:
            title, entries = parse_long_term_markdown(markdown)
            revision = int(store.get("revision") or 0) if store else 0
    return {
        "title": title,
        "entries": entries,
        "markdown": markdown,
        "projection_hash": projection_hash,
        "revision": revision,
        "tokens": estimate_tokens(markdown),
    }


def public_active_entries(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": entry["id"],
            "section": entry.get("section") or "",
            "text": entry.get("text") or "",
            "importance": int(entry.get("importance") or 3),
            "protected": bool(entry.get("protected")),
        }
        for entry in snapshot.get("entries") or []
    ]


def _exact_operation(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise LongTermMemoryError("each operation must be an object")
    op = str(value.get("op") or "").strip().lower()
    allowed = {
        "add": {"op", "text", "section", "importance", "protected", "source_fingerprints"},
        "revise": {"op", "source_id", "text", "section", "importance", "protected", "source_fingerprints"},
        "merge": {"op", "source_ids", "text", "section", "importance", "protected", "source_fingerprints"},
        "archive": {"op", "source_ids", "reason"},
    }
    if op not in allowed:
        raise LongTermMemoryError(f"unsupported long-term memory operation: {op or '<empty>'}")
    unknown = set(value) - allowed[op]
    if unknown:
        raise LongTermMemoryError(
            f"{op} contains unknown fields: {', '.join(sorted(unknown))}"
        )
    return {**value, "op": op}


def _archive_record(
    entry: dict[str, Any],
    *,
    revision: int,
    reason: str,
    replacement_id: str = "",
) -> dict[str, Any]:
    return {
        "archive_id": f"archive_{uuid4().hex}",
        "revision": revision,
        "reason": reason,
        "replacement_id": replacement_id,
        "entry": deepcopy(entry),
    }


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _append_json_lines(path: Path, records: list[dict[str, Any]]) -> None:
    if not records:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def apply_long_term_operations(
    character: str,
    snapshot: dict[str, Any],
    operations: list[dict[str, Any]],
    *,
    max_tokens: int,
) -> dict[str, Any]:
    """Validate and atomically apply one recoverable MemoryAgent operation batch."""
    if not isinstance(operations, list) or len(operations) > MAX_OPERATIONS:
        raise LongTermMemoryError(
            f"operations must be an array with at most {MAX_OPERATIONS} items"
        )
    if not operations:
        return {
            "written": False,
            "reason": "unchanged",
            "tokens": int(snapshot.get("tokens") or 0),
            "max_tokens": max_tokens,
        }

    with _character_lock(character):
        markdown_path = _markdown_path(character)
        current_markdown = (
            markdown_path.read_text(encoding="utf-8")
            if markdown_path.exists()
            else ""
        )
        if _content_hash(current_markdown) != snapshot.get("projection_hash"):
            raise LongTermMemoryError("stale_long_term")

        entries = deepcopy(snapshot.get("entries") or [])
        by_id = {entry["id"]: entry for entry in entries}
        original_count = len(entries)
        next_revision = int(snapshot.get("revision") or 0) + 1
        archives: list[dict[str, Any]] = []
        retired_by_merge: set[str] = set()
        retired_by_archive: set[str] = set()

        def require_entry(entry_id: Any, field: str) -> dict[str, Any]:
            value = _required_text(entry_id, field, max_chars=80)
            entry = by_id.get(value)
            if entry is None:
                raise LongTermMemoryError(f"{field} references unknown memory: {value}")
            if value in retired_by_merge or value in retired_by_archive:
                raise LongTermMemoryError(f"{field} reuses a retired memory: {value}")
            return entry

        for raw_operation in operations:
            operation = _exact_operation(raw_operation)
            op = operation["op"]
            if op == "add":
                text = _required_text(operation.get("text"), "add.text")
                if any(str(entry.get("text") or "").strip() == text for entry in entries):
                    continue
                importance = _importance(operation.get("importance"))
                entries.append(_new_entry(
                    text=text,
                    section=str(operation.get("section") or "").strip(),
                    importance=importance,
                    protected=bool(operation.get("protected")),
                    source_fingerprints=_string_list(
                        operation.get("source_fingerprints"),
                        "add.source_fingerprints",
                        maximum=24,
                    ),
                ))
                by_id[entries[-1]["id"]] = entries[-1]
                continue

            if op == "revise":
                entry = require_entry(operation.get("source_id"), "revise.source_id")
                old = deepcopy(entry)
                text = _required_text(operation.get("text"), "revise.text")
                proposed_importance = _importance(
                    operation.get("importance"),
                    default=int(entry.get("importance") or 3),
                )
                entry["text"] = text
                if "section" in operation:
                    entry["section"] = str(operation.get("section") or "").strip()[:80]
                entry["importance"] = max(
                    int(entry.get("importance") or 3),
                    proposed_importance,
                )
                entry["protected"] = bool(
                    entry.get("protected")
                    or operation.get("protected")
                    or entry["importance"] >= 5
                )
                extra_sources = _string_list(
                    operation.get("source_fingerprints"),
                    "revise.source_fingerprints",
                    maximum=24,
                )
                entry["source_fingerprints"] = list(dict.fromkeys(
                    list(entry.get("source_fingerprints") or []) + extra_sources
                ))
                archives.append(_archive_record(
                    old,
                    revision=next_revision,
                    reason="revised",
                    replacement_id=entry["id"],
                ))
                continue

            source_ids = _string_list(
                operation.get("source_ids"),
                f"{op}.source_ids",
                maximum=MAX_MERGE_SOURCES,
            )
            minimum = 2 if op == "merge" else 1
            if len(source_ids) < minimum:
                raise LongTermMemoryError(
                    f"{op}.source_ids must contain at least {minimum} memories"
                )
            source_entries = [
                require_entry(source_id, f"{op}.source_ids")
                for source_id in source_ids
            ]

            if op == "archive":
                blocked = [
                    entry["id"]
                    for entry in source_entries
                    if entry.get("protected") or int(entry.get("importance") or 3) > 2
                ]
                if blocked:
                    raise LongTermMemoryError(
                        f"archive cannot remove protected or important memories: {', '.join(blocked)}"
                    )
                reason = _required_text(
                    operation.get("reason"),
                    "archive.reason",
                    max_chars=240,
                )
                retired_by_archive.update(source_ids)
                for entry in source_entries:
                    archives.append(_archive_record(
                        entry,
                        revision=next_revision,
                        reason=reason,
                    ))
                continue

            text = _required_text(operation.get("text"), "merge.text")
            importance = max(
                max(int(entry.get("importance") or 3) for entry in source_entries),
                _importance(operation.get("importance")),
            )
            replacement = _new_entry(
                text=text,
                section=(
                    str(operation.get("section") or "").strip()
                    or str(source_entries[0].get("section") or "")
                ),
                importance=importance,
                protected=bool(
                    operation.get("protected")
                    or any(entry.get("protected") for entry in source_entries)
                ),
                source_fingerprints=list(dict.fromkeys(
                    [
                        fingerprint
                        for entry in source_entries
                        for fingerprint in entry.get("source_fingerprints") or []
                    ]
                    + _string_list(
                        operation.get("source_fingerprints"),
                        "merge.source_fingerprints",
                        maximum=24,
                    )
                )),
                merged_from=source_ids,
            )
            entries.append(replacement)
            by_id[replacement["id"]] = replacement
            retired_by_merge.update(source_ids)
            for entry in source_entries:
                archives.append(_archive_record(
                    entry,
                    revision=next_revision,
                    reason="merged",
                    replacement_id=replacement["id"],
                ))

        merge_limit = max(2, math.ceil(max(1, original_count) * 0.25))
        if len(retired_by_merge) > merge_limit:
            raise LongTermMemoryError(
                f"one refresh may merge at most {merge_limit} active memories"
            )
        archive_limit = max(1, math.ceil(max(1, original_count) * 0.1))
        if len(retired_by_archive) > archive_limit:
            raise LongTermMemoryError(
                f"one refresh may archive at most {archive_limit} active memories"
            )

        retired = retired_by_merge | retired_by_archive
        entries = [entry for entry in entries if entry["id"] not in retired]
        if original_count and not entries:
            raise LongTermMemoryError("a refresh cannot remove every active memory")

        markdown = render_long_term_markdown(str(snapshot.get("title") or ""), entries)
        if markdown == current_markdown:
            return {
                "written": False,
                "reason": "unchanged",
                "tokens": estimate_tokens(current_markdown),
                "max_tokens": max_tokens,
            }

        new_hash = _content_hash(markdown)
        store = {
            "version": STORE_VERSION,
            "revision": next_revision,
            "title": str(snapshot.get("title") or ""),
            "entries": entries,
            "projection_hash": new_hash,
        }
        change = {
            "revision": next_revision,
            "previous_hash": snapshot.get("projection_hash"),
            "new_hash": new_hash,
            "operations": operations,
            "active_tokens": estimate_tokens(markdown),
            "max_tokens": max_tokens,
        }

        # Archive originals before replacing the active projection. If a later
        # write fails, recovery data still exists and the next refresh imports
        # the visible Markdown as the authoritative manual state.
        _append_json_lines(_archive_path(character), archives)
        _atomic_write_text(markdown_path, markdown)
        _atomic_write_text(
            _store_path(character),
            json.dumps(store, ensure_ascii=False, indent=2) + "\n",
        )
        _append_json_lines(_changes_path(character), [change])

        active_tokens = estimate_tokens(markdown)
        return {
            "written": True,
            "long_term": markdown,
            "tokens": active_tokens,
            "max_tokens": max_tokens,
            "over_capacity": active_tokens > max_tokens,
            "operation_count": len(operations),
        }


def save_manual_long_term(character: str, content: str) -> None:
    """Atomically save a user edit; the next refresh re-imports it as baseline."""
    with _character_lock(character):
        path = _markdown_path(character)
        previous = path.read_text(encoding="utf-8") if path.exists() else ""
        next_content = str(content or "")
        if next_content == previous:
            return
        previous_store = _read_store(character)
        if (
            previous_store
            and previous_store.get("projection_hash") == _content_hash(previous)
        ):
            previous_entries = deepcopy(previous_store.get("entries") or [])
            revision = int(previous_store.get("revision") or 0) + 1
        else:
            _, previous_entries = parse_long_term_markdown(previous)
            revision = int(previous_store.get("revision") or 0) + 1 if previous_store else 1
        archives = [
            _archive_record(
                entry,
                revision=revision,
                reason="manual_replacement",
            )
            for entry in previous_entries
        ]
        _append_json_lines(_archive_path(character), archives)
        _atomic_write_text(path, next_content)
        _append_json_lines(_changes_path(character), [{
            "revision": revision,
            "previous_hash": _content_hash(previous),
            "new_hash": _content_hash(next_content),
            "operations": [{"op": "manual_replace"}],
        }])
