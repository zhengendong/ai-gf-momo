"""Durable, evidence-bound candidates for optional long-term memory review."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import settings

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(character: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(character, threading.Lock())


def _path(character: str) -> Path:
    return settings.get_memory_dir(character) / "memory_proposals.jsonl"


def _read(character: str) -> list[dict[str, Any]]:
    path = _path(character)
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append(value)
    return records


def _write(character: str, records: list[dict[str, Any]]) -> None:
    path = _path(character)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".jsonl.tmp")
    text = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in records)
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def queue_memory_proposal(
    character: str,
    *,
    turn_id: str,
    current_evidence: str,
    arguments: dict[str, Any],
    allowed_evidence_ids: set[str],
) -> dict[str, Any]:
    category = str(arguments.get("category") or "").strip()
    candidate = str(arguments.get("candidate") or "").strip()
    basis = str(arguments.get("basis") or "").strip()
    review = str(arguments.get("review") or "").strip()
    evidence_ids = [str(value).strip() for value in arguments.get("evidence_message_ids") or []]
    allowed_categories = {
        "user_profile", "preference", "boundary", "commitment",
        "relationship_milestone", "stable_experience", "recurring_pattern",
    }
    if category not in allowed_categories or not candidate:
        raise ValueError("memory proposal category or candidate is invalid")
    if basis not in {"user_explicit", "agent_inferred"}:
        raise ValueError("memory proposal basis is invalid")
    if review not in {"immediate", "next_cycle"}:
        raise ValueError("memory proposal review mode is invalid")
    if review == "immediate" and basis != "user_explicit":
        raise ValueError("immediate memory review requires explicit user evidence")
    if not evidence_ids or any(value not in allowed_evidence_ids for value in evidence_ids):
        raise ValueError("memory proposal references unknown evidence")

    normalized = " ".join(candidate.lower().split())
    proposal_id = "memory_" + hashlib.sha256(
        f"{character}\0{turn_id}\0{category}\0{normalized}".encode("utf-8")
    ).hexdigest()[:24]
    record = {
        "proposal_id": proposal_id,
        "turn_id": turn_id,
        "status": "pending",
        "category": category,
        "candidate": candidate,
        "basis": basis,
        "evidence_message_ids": evidence_ids,
        "evidence": str(current_evidence or "").strip(),
        "review": review,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    with _lock(character):
        records = _read(character)
        existing = next((item for item in records if item.get("proposal_id") == proposal_id), None)
        if existing:
            return deepcopy(existing)
        records.append(record)
        _write(character, records)
    return deepcopy(record)


def pending_proposal_evidence(character: str) -> tuple[str, list[str]]:
    with _lock(character):
        records = [item for item in _read(character) if item.get("status") == "pending"]
    if not records:
        return "", []
    blocks = []
    ids = []
    for item in records:
        ids.append(str(item.get("proposal_id") or ""))
        blocks.append(
            "### Momo 提交的长期记忆审核候选\n"
            f"- 类别：{item.get('category')}\n"
            f"- 候选：{item.get('candidate')}\n"
            f"- 依据：{item.get('basis')}\n"
            f"- 原始证据：\n{item.get('evidence') or '（无）'}"
        )
    return "\n\n".join(blocks), ids


def mark_proposals_reviewed(
    character: str,
    proposal_ids: list[str],
    *,
    result: dict[str, Any] | None,
) -> None:
    wanted = set(proposal_ids)
    if not wanted:
        return
    with _lock(character):
        records = _read(character)
        changed = False
        for item in records:
            if item.get("proposal_id") not in wanted or item.get("status") != "pending":
                continue
            item["status"] = "reviewed"
            item["reviewed_at"] = datetime.now(timezone.utc).isoformat()
            item["review_result"] = {
                "written": bool((result or {}).get("written")),
                "reason": str((result or {}).get("reason") or "reviewed"),
            }
            changed = True
        if changed:
            _write(character, records)
