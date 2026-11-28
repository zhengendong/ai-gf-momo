"""Small-context World projection and deterministic commit boundary."""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from ..config import settings
from ..core.state import capture_state_snapshot
from ..core.wardrobe import DEFAULT_SLOTS, GARMENT_CATEGORIES, empty_wardrobe, normalize_wardrobe
from ..core.world import WorldReceipt, apply_world_operations, inspect_world
from ..tools.agent_tools import world_projection_tool_schema

logger = logging.getLogger(__name__)


class WorldProjectionError(RuntimeError):
    """The fixed narrative could not be safely projected into World."""


@dataclass(frozen=True)
class WorldProjectionResult:
    state_snapshot: dict[str, Any]
    changed: bool
    scene_changed: bool
    receipt: dict[str, Any] | None


class WorldProjector:
    """Commit strict World facts and establish exceptional scene-first turns."""

    def __init__(self, llm_client):
        self.llm = llm_client
        self._establishment_prompt: str | None = None
        self._projection_prompt: str | None = None

    def establishment_prompt(self) -> str:
        if self._establishment_prompt is None:
            path = settings.config_dir / "world_establisher.md"
            self._establishment_prompt = path.read_text(encoding="utf-8").strip()
        return self._establishment_prompt

    def projection_prompt(self) -> str:
        if self._projection_prompt is None:
            path = settings.config_dir / "world_projector.md"
            self._projection_prompt = path.read_text(encoding="utf-8").strip()
        return self._projection_prompt

    async def project_and_commit(
        self,
        *,
        character: str,
        reply: str,
        interaction_mode: str = "chat",
    ) -> WorldProjectionResult:
        """Project a fixed reply against current World without reloading dialogue context."""
        current = inspect_world(character)
        tool = world_projection_tool_schema(initializing=False, establishment=False)
        payload = {
            "fixed_reply": reply,
            "current_world": current,
        }
        last_error: Exception | None = None
        for attempt in range(2):
            request = dict(payload)
            if attempt and last_error:
                request["repair"] = {
                    "error": str(last_error),
                    "instruction": (
                        "保持 fixed_reply 不变，只修复 world_project 参数；"
                        "无法从固定回复确认的变化保持 null。"
                    ),
                }
            try:
                message = await self.llm.tool_call(
                    messages=[
                        {"role": "system", "content": self.projection_prompt()},
                        {"role": "user", "content": json.dumps(request, ensure_ascii=False)},
                    ],
                    tools=[tool],
                    temperature=0.0,
                    max_tokens=2048,
                )
                arguments = _parse_single_tool(message, "world_project")
                return self._commit(
                    character=character,
                    arguments=arguments,
                    initializing=False,
                    interaction_mode=interaction_mode,
                )
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "World projection failed: character=%s attempt=%s/2 error=%s",
                    character,
                    attempt + 1,
                    exc,
                )
        raise WorldProjectionError(str(last_error or "World projection failed"))

    async def establish_and_commit(
        self,
        *,
        character: str,
        narrative_system_prompt: str,
        narrative_context: str,
        interaction_mode: str,
        rebuild_from_scratch: bool = False,
    ) -> WorldProjectionResult:
        """Establish an opening/transition World before narrative output."""
        if not (
            interaction_mode.startswith("initial_scene")
            or interaction_mode == "scene_transition"
        ):
            raise WorldProjectionError("World establishment is only valid for scene tasks")

        world = inspect_world(character)
        initializing = rebuild_from_scratch or not bool(world.get("initialized"))
        tool = world_projection_tool_schema(initializing=initializing, establishment=True)
        last_error: Exception | None = None
        for attempt in range(2):
            messages = [
                {
                    "role": "system",
                    "content": (
                        f"{narrative_system_prompt.strip()}\n\n"
                        f"{self.establishment_prompt()}"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"{narrative_context}\n\n"
                        f"World 并发版本：{int(world.get('version') or 0)}。"
                        + (
                            "旧 World 已失效；本次必须从剧情上下文完整重建五槽服饰与完整场景，不继承旧服饰或场景事实。"
                            if rebuild_from_scratch else ""
                        )
                    ),
                },
            ]
            if attempt and last_error:
                messages.append({
                    "role": "user",
                    "content": (
                        f"# 协议修复\n上次 World 参数无效：{last_error}。"
                        "保持同一个场景决定，只修复 world_project 参数。"
                    ),
                })
            try:
                message = await self.llm.tool_call(
                    messages=messages,
                    tools=[tool],
                    temperature=0.2 if attempt == 0 else 0.0,
                    max_tokens=1800,
                )
                arguments = _parse_single_tool(message, "world_project")
                return self._commit(
                    character=character,
                    arguments=arguments,
                    initializing=initializing,
                    interaction_mode=interaction_mode,
                )
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "World establishment failed: character=%s mode=%s attempt=%s error=%s",
                    character,
                    interaction_mode,
                    attempt + 1,
                    exc,
                )
        raise WorldProjectionError(str(last_error or "World establishment failed"))

    @staticmethod
    def capture_current(character: str) -> dict[str, Any]:
        return capture_state_snapshot(character)

    @staticmethod
    def _commit(
        *, character: str, arguments: dict[str, Any], initializing: bool,
        interaction_mode: str,
    ) -> WorldProjectionResult:
        if set(arguments) != {"expected_version", "wardrobe", "scene"}:
            raise WorldProjectionError("world_project fields do not match the contract")
        expected = int(arguments.get("expected_version", -1))
        current = inspect_world(character)
        if expected != int(current.get("version") or 0):
            raise WorldProjectionError(
                f"World version conflict: expected {expected}, actual {current.get('version')}"
            )
        wardrobe_value = arguments.get("wardrobe")
        scene_value = arguments.get("scene")
        scene_changed = bool(
            isinstance(scene_value, dict)
            and scene_value != (current.get("scene") or {})
        )
        if initializing and (not isinstance(wardrobe_value, dict) or not isinstance(scene_value, dict)):
            raise WorldProjectionError("initial World requires complete wardrobe and scene")
        if interaction_mode == "scene_transition" and not isinstance(scene_value, dict):
            raise WorldProjectionError("scene transition requires a completed scene projection")

        operations: list[dict[str, Any]] = []
        if isinstance(wardrobe_value, dict):
            operations.append({
                "domain": "wardrobe",
                "operation": "replace",
                "wardrobe": _canonical_wardrobe(wardrobe_value),
                "empty_slots": list(DEFAULT_SLOTS),
            })
        if isinstance(scene_value, dict):
            operations.append({
                "domain": "scene",
                "operation": "set",
                "scene": deepcopy(scene_value),
            })
        if not operations:
            return WorldProjectionResult(
                state_snapshot=capture_state_snapshot(character),
                changed=False,
                scene_changed=False,
                receipt=None,
            )
        receipt: WorldReceipt = apply_world_operations(
            character,
            operations,
            expected_version=expected,
            initialize=initializing,
        )
        return WorldProjectionResult(
            state_snapshot=capture_state_snapshot(character),
            changed=bool(receipt.changed),
            scene_changed=scene_changed and bool(receipt.changed),
            receipt=receipt.to_dict(),
        )


def _parse_single_tool(message: dict, expected_name: str) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise WorldProjectionError("model message must be an object")
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or len(calls) != 1:
        raise WorldProjectionError(f"model must call {expected_name} exactly once")
    function = calls[0].get("function") if isinstance(calls[0], dict) else None
    if not isinstance(function, dict) or function.get("name") != expected_name:
        raise WorldProjectionError(f"unexpected tool; expected {expected_name}")
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        arguments = json.loads(arguments)
    if not isinstance(arguments, dict):
        raise WorldProjectionError("tool arguments must be an object")
    return arguments


def _canonical_wardrobe(value: dict[str, Any]) -> dict[str, Any]:
    if set(value) != set(DEFAULT_SLOTS):
        raise WorldProjectionError("wardrobe projection requires all five slots")
    wardrobe = empty_wardrobe()
    for slot in DEFAULT_SLOTS:
        entries = value.get(slot)
        if not isinstance(entries, list):
            raise WorldProjectionError(f"wardrobe.{slot} must be an array")
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"id", "category", "tag"}:
                raise WorldProjectionError(f"wardrobe.{slot} contains an invalid garment")
            item_id = str(entry.get("id") or "").strip()
            category = str(entry.get("category") or "").strip().lower()
            tag = "_".join(str(entry.get("tag") or "").strip().lower().split())
            if not item_id or not tag:
                raise WorldProjectionError(f"wardrobe.{slot} contains an empty garment")
            allowed = {
                "upper": {"underwear", "outerwear"},
                "lower": {"underwear", "outerwear"},
                "legwear": {"legwear"},
                "footwear": {"footwear"},
                "accessories": {"accessory"},
            }
            if category not in GARMENT_CATEGORIES or category not in allowed[slot]:
                raise WorldProjectionError(
                    f"garment {item_id} category {category or '<empty>'} is invalid for {slot}"
                )
            existing = wardrobe["items"].get(item_id)
            if existing is None:
                existing = {"slots": [], "category": category, "tags": [tag]}
                wardrobe["items"][item_id] = existing
            elif existing["category"] != category or existing["tags"] != [tag]:
                raise WorldProjectionError(f"garment {item_id} is inconsistent across slots")
            if slot in existing["slots"]:
                raise WorldProjectionError(f"garment {item_id} is duplicated in {slot}")
            existing["slots"].append(slot)
            wardrobe["layers"][slot].append(item_id)
    return normalize_wardrobe(wardrobe)
