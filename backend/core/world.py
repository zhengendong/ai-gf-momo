"""Deterministic virtual-world operations controlled by Momo.

World code never interprets role-play prose.  It applies explicit, validated
operations to the canonical snapshot and returns observations that the same
Agent must see before it can finalize a turn.
"""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any
from uuid import uuid4

from .state import capture_state_snapshot, commit_world_snapshot, normalize_scene
from .wardrobe import (
    empty_wardrobe,
    normalize_wardrobe,
    reduce_wardrobe,
    wardrobe_agent_view,
)


class WorldOperationError(ValueError):
    """An explicit world operation could not be validated or committed."""


_CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


@dataclass(frozen=True)
class WorldReceipt:
    receipt_id: str
    success: bool
    previous_version: int
    new_version: int
    changed: bool
    observation: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def inspect_world(character: str) -> dict[str, Any]:
    """Return the structured observation exposed to the controlling Agent."""
    snapshot = capture_state_snapshot(character)
    initialized = bool(snapshot.get("initialized"))
    wardrobe = snapshot.get("wardrobe")
    return {
        "version": int(snapshot.get("version") or 0),
        "initialized": initialized,
        "wardrobe": wardrobe_agent_view(wardrobe or empty_wardrobe()) if initialized else None,
        "scene": deepcopy(snapshot.get("scene")) if initialized else None,
    }


def apply_world_operations(
    character: str,
    operations: list[dict[str, Any]],
    *,
    expected_version: int,
    initialize: bool = False,
) -> WorldReceipt:
    """Reduce one atomic operation batch and persist it after full validation."""
    if not isinstance(operations, list) or not operations:
        raise WorldOperationError("world.apply requires a non-empty operations array")

    previous = capture_state_snapshot(character)
    actual_version = int(previous.get("version") or 0)
    if actual_version != int(expected_version):
        raise WorldOperationError(
            f"world version conflict: expected {expected_version}, actual {actual_version}"
        )

    if previous.get("initialized") is False and not initialize:
        raise WorldOperationError("world is uninitialized; the first transaction must set initialize=true")

    wardrobe = normalize_wardrobe(previous.get("wardrobe") or empty_wardrobe())
    wardrobe_operations: list[dict[str, Any]] = []
    scene = normalize_scene(previous.get("scene"))
    scene_changed = False

    for raw in operations:
        if not isinstance(raw, dict):
            raise WorldOperationError("every world operation must be an object")
        operation = _normalize_operation(raw)
        domain = operation["domain"]
        action = operation["operation"]
        if domain == "wardrobe":
            wardrobe_operations.append(operation)
            continue
        if domain == "scene" and action in {"set", "replace", "update", "change"}:
            raw_scene = operation.get("scene")
            if not isinstance(raw_scene, dict):
                raise WorldOperationError("scene.set requires a structured scene object")
            required_scene_fields = {"story_time", "location", "visual_environment"}
            if set(raw_scene) != required_scene_fields:
                raise WorldOperationError("scene.set requires exactly story_time, location and visual_environment")
            visual_environment = raw_scene.get("visual_environment")
            if not isinstance(visual_environment, list) or len(visual_environment) > 3:
                raise WorldOperationError("scene.visual_environment must contain at most three items")
            if any(_CJK_PATTERN.search(str(item or "")) for item in visual_environment):
                raise WorldOperationError(
                    "scene.visual_environment items must be concise English visual phrases"
                )
            candidate = normalize_scene(raw_scene)
            if not candidate.get("story_time") or not candidate.get("location"):
                raise WorldOperationError("scene.set requires story_time and location")
            scene = candidate
            scene_changed = True
            continue
        raise WorldOperationError(f"unsupported world operation: {domain}.{action}")

    if initialize:
        required_slots = {"upper", "lower", "legwear", "footwear"}
        supplied_slots = {
            slot
            for operation in wardrobe_operations
            for slot in _operation_slots(operation)
        }
        supplied_slots.update(
            str(slot or "").strip().lower()
            for operation in wardrobe_operations
            for slot in (operation.get("empty_slots") or [])
            if str(slot or "").strip()
        )
        if not required_slots.issubset(supplied_slots):
            raise WorldOperationError("initial world requires complete wardrobe slots")
        if not scene_changed:
            raise WorldOperationError("initial world requires an explicit scene.set operation")

    try:
        next_wardrobe = reduce_wardrobe(wardrobe, wardrobe_operations)
        frozen, changed = commit_world_snapshot(
            character,
            wardrobe=next_wardrobe,
            scene=scene,
            expected_version=actual_version,
            initialize=initialize,
        )
    except (TypeError, ValueError) as exc:
        raise WorldOperationError(str(exc)) from exc

    observation = {
        "initialized": bool(frozen.get("initialized")),
        "wardrobe": wardrobe_agent_view(frozen.get("wardrobe") or empty_wardrobe()),
        "scene": deepcopy(frozen.get("scene")),
    }
    return WorldReceipt(
        receipt_id=f"world_{uuid4().hex}",
        success=True,
        previous_version=actual_version,
        new_version=int(frozen.get("version") or actual_version),
        changed=changed,
        observation=deepcopy(observation),
    )


def _normalize_operation(value: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(value)
    raw_op = str(result.get("op") or result.get("operation") or result.get("type") or "").strip().lower()
    domain = str(result.get("domain") or "").strip().lower()
    if "." in raw_op:
        prefix, action = raw_op.split(".", 1)
        domain = domain or prefix
    else:
        action = raw_op
    if not domain and action in {"remove", "wear", "replace", "replace_outfit"}:
        domain = "wardrobe"
    result["domain"] = domain
    result["operation"] = action.removeprefix(f"{domain}.") if domain else action
    return result


def _operation_slots(operation: dict[str, Any]) -> set[str]:
    slots: set[str] = set()
    value = operation.get("slot") or operation.get("slots")
    raw_values = value if isinstance(value, list) else [value]
    slots.update(str(item or "").strip().lower() for item in raw_values if str(item or "").strip())
    for garment in operation.get("garments") or []:
        garment_slots = garment.get("slots") if isinstance(garment, dict) else []
        garment_slots = garment_slots if isinstance(garment_slots, list) else [garment_slots]
        slots.update(str(item or "").strip().lower() for item in garment_slots if str(item or "").strip())
    wardrobe = operation.get("wardrobe")
    if isinstance(wardrobe, dict) and isinstance(wardrobe.get("layers"), dict):
        slots.update(
            str(slot or "").strip().lower()
            for slot in wardrobe["layers"]
            if str(slot or "").strip()
        )
    return slots
