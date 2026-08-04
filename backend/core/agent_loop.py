"""Single-controller ReAct loop for the role-playing Momo Agent."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from ..config import settings
from ..models.schemas import AgentOutput
from .image_job import ImageJob, build_image_job, normalize_image_request
from .state import capture_state_snapshot, restore_world_snapshot
from .world import WorldOperationError, apply_world_operations, inspect_world
from .wardrobe import DEFAULT_SLOTS, GARMENT_CATEGORIES, empty_wardrobe

logger = logging.getLogger(__name__)


class AgentLoopError(RuntimeError):
    """The Agent did not reach a safe terminal action."""


@dataclass
class AgentLoopResult:
    output: AgentOutput
    state_snapshot: dict[str, Any]
    state_changed: bool
    image_job: ImageJob | None
    steps: int
    receipts: list[dict[str, Any]] = field(default_factory=list)
    context_usage: dict[str, Any] = field(default_factory=dict)


@dataclass
class _TurnState:
    character: str
    interaction_mode: str
    initializing: bool = False
    active_skills: set[str] = field(default_factory=set)
    receipts: dict[str, dict[str, Any]] = field(default_factory=dict)
    state_changed: bool = False
    scene_committed: bool = False
    pending_shot: dict[str, Any] | None = None
    pending_render_intent: str = ""
    pending_snapshot: dict[str, Any] | None = None
    image_receipt_id: str | None = None


class AgentLoop:
    """Let one Momo Agent select tools until it explicitly finalizes the turn."""

    def __init__(self, momo_agent, *, max_steps: int = 8):
        self.momo = momo_agent
        self.max_steps = max(2, int(max_steps))

    async def run(
        self,
        *,
        character: str,
        initial_prompt: str,
        interaction_mode: str = "chat",
    ) -> AgentLoopResult:
        opening_snapshot = capture_state_snapshot(character)
        try:
            return await self._run_steps(
                character=character,
                initial_prompt=initial_prompt,
                interaction_mode=interaction_mode,
            )
        except Exception:
            # Restore unconditionally: a failed file replacement could have
            # updated status.md before the structured version became visible.
            restore_world_snapshot(character, opening_snapshot)
            raise

    async def _run_steps(
        self,
        *,
        character: str,
        initial_prompt: str,
        interaction_mode: str,
    ) -> AgentLoopResult:
        turn = _TurnState(
            character=character,
            interaction_mode=interaction_mode,
            initializing=interaction_mode.startswith("initial_scene"),
        )
        momo_turn = self.momo.begin_turn(character=character, prompt=initial_prompt)
        for step_number in range(1, self.max_steps + 1):
            step = await self.momo.step(
                turn=momo_turn,
                active_skills=set(turn.active_skills),
                initializing=turn.initializing,
                interaction_mode=turn.interaction_mode,
            )
            tool = step.tool_call.tool.strip()
            arguments = step.tool_call.arguments
            logger.info(
                "Momo selected tool: character=%s step=%s tool=%s active_skills=%s",
                character,
                step_number,
                tool,
                sorted(turn.active_skills),
            )
            if tool == "turn.finalize":
                try:
                    result = self._finalize(turn, arguments, step_number)
                    result.context_usage = dict(
                        getattr(momo_turn, "context_usage", {}) or {}
                    )
                    logger.info(
                        "Momo tool completed: character=%s step=%s tool=%s success=true",
                        character,
                        step_number,
                        tool,
                    )
                    return result
                except Exception as exc:
                    logger.info(
                        "Momo tool completed: character=%s step=%s tool=%s success=false error=%s",
                        character,
                        step_number,
                        tool,
                        type(exc).__name__,
                    )
                    self.momo.observe(momo_turn, step.tool_call.call_id, {
                        "success": False,
                        "error": str(exc),
                        "world": inspect_world(character),
                    })
                    continue

            try:
                observation = self._execute(turn, tool, arguments)
            except Exception as exc:
                observation = {
                    "success": False,
                    "error": str(exc),
                    "world": inspect_world(character),
                }
            logger.info(
                "Momo tool completed: character=%s step=%s tool=%s success=%s",
                character,
                step_number,
                tool,
                bool(observation.get("success")),
            )
            self.momo.observe(momo_turn, step.tool_call.call_id, observation)
        raise AgentLoopError(f"Agent exceeded the {self.max_steps}-step tool budget")

    def _execute(
        self,
        turn: _TurnState,
        tool: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        if tool == "world.inspect":
            return {"success": True, "world": inspect_world(turn.character)}

        if tool == "world.initialize":
            if not turn.initializing:
                raise WorldOperationError("world.initialize is only available before the initial scene")
            operations = [
                {
                    "op": "wardrobe.replace",
                    "wardrobe": _canonical_wardrobe(arguments.get("wardrobe")),
                },
                {
                    "op": "scene.set",
                    "scene": _canonical_scene(arguments.get("scene")),
                },
            ]
            value = self._commit_world_change(turn, arguments, operations, initialize=True)
            turn.initializing = False
            return value

        if tool == "wardrobe.remove":
            return self._commit_world_change(turn, arguments, [{
                "op": "wardrobe.remove",
                "item_id": _required_text(arguments.get("item_id"), "item_id"),
            }])

        if tool == "wardrobe.wear":
            garment = _canonical_wear_garment(arguments.get("garment"))
            return self._commit_world_change(turn, arguments, [{
                "op": "wardrobe.wear",
                "garment": garment,
                "position": garment.pop("position"),
            }])

        if tool == "wardrobe.replace":
            return self._commit_world_change(turn, arguments, [{
                "op": "wardrobe.replace",
                "wardrobe": _canonical_wardrobe(arguments.get("wardrobe")),
            }])

        if tool == "scene.set":
            value = self._commit_world_change(turn, arguments, [{
                "op": "scene.set",
                "scene": _canonical_scene(arguments.get("scene")),
            }])
            turn.scene_committed = True
            return value

        if tool == "skill.load":
            name = str(arguments.get("name") or "").strip()
            if name != "image_generation":
                raise AgentLoopError(f"unknown skill: {name or '<empty>'}")
            _read_image_skill()
            turn.active_skills.add(name)
            return {
                "success": True,
                "skill": name,
                "tools_enabled": ["image_create", "image_cancel"],
                "loaded_instructions": _active_skill_prompt(turn.active_skills),
            }

        if tool == "image.cancel":
            if "image_generation" not in turn.active_skills:
                raise AgentLoopError("image.cancel requires skill.load(image_generation)")
            if turn.pending_shot is None or not turn.image_receipt_id:
                raise AgentLoopError("there is no pending image to cancel")
            canceled_id = turn.image_receipt_id
            receipt = turn.receipts.get(canceled_id)
            if receipt is not None:
                receipt["status"] = "canceled"
            turn.pending_shot = None
            turn.pending_render_intent = ""
            turn.pending_snapshot = None
            turn.image_receipt_id = None
            return {
                "success": True,
                "canceled_receipt_id": canceled_id,
                "world": inspect_world(turn.character),
            }

        if tool == "image.create":
            if "image_generation" not in turn.active_skills:
                raise AgentLoopError("image.create requires skill.load(image_generation)")
            if turn.pending_shot is not None:
                raise AgentLoopError("only one image may be created per turn")
            snapshot = capture_state_snapshot(turn.character)
            requested_version = int(arguments.get("state_version"))
            actual_version = int(snapshot.get("version") or 0)
            if snapshot.get("initialized") is False:
                raise AgentLoopError("cannot create an image from an uninitialized World")
            if requested_version != actual_version:
                raise AgentLoopError(
                    f"image state version conflict: requested {requested_version}, actual {actual_version}"
                )
            shot = normalize_image_request(arguments)
            receipt_id = f"image_{uuid4().hex}"
            turn.pending_shot = shot
            turn.pending_render_intent = str(arguments.get("render_intent") or "").strip()
            turn.pending_snapshot = snapshot
            turn.image_receipt_id = receipt_id
            receipt = {
                "receipt_id": receipt_id,
                "success": True,
                "state_version": actual_version,
                "render_intent": turn.pending_render_intent,
                "shot": shot,
                "status": "ready",
            }
            turn.receipts[receipt_id] = receipt
            return receipt

        raise AgentLoopError(f"unknown tool: {tool}")

    def _commit_world_change(
        self,
        turn: _TurnState,
        arguments: dict[str, Any],
        operations: list[dict[str, Any]],
        *,
        initialize: bool = False,
    ) -> dict[str, Any]:
        if turn.pending_shot is not None:
            raise AgentLoopError("world cannot change after image.create in the same turn")
        if turn.initializing and not initialize:
            raise WorldOperationError("uninitialized World requires world.initialize")
        expected_version = arguments.get("expected_version")
        if isinstance(expected_version, bool) or not isinstance(expected_version, int):
            raise WorldOperationError("expected_version must be an integer")
        receipt = apply_world_operations(
            turn.character,
            operations,
            expected_version=expected_version,
            initialize=initialize,
        )
        value = receipt.to_dict()
        turn.receipts[receipt.receipt_id] = value
        turn.state_changed = turn.state_changed or receipt.changed
        return value

    def _finalize(
        self,
        turn: _TurnState,
        arguments: dict[str, Any],
        steps: int,
    ) -> AgentLoopResult:
        reply = str(arguments.get("reply") or "").strip()
        if not reply:
            raise AgentLoopError("turn.finalize requires a non-empty reply")
        snapshot = capture_state_snapshot(turn.character)
        if turn.interaction_mode.startswith("initial_scene") and not snapshot.get("initialized"):
            raise AgentLoopError("initial scene cannot finalize before World initialization")
        if turn.interaction_mode == "scene_transition" and not turn.scene_committed:
            raise AgentLoopError("scene transition cannot finalize before scene.set succeeds")

        observed_version = arguments.get("observed_world_version")
        if observed_version is None:
            raise AgentLoopError("turn.finalize requires observed_world_version")
        if int(observed_version) != int(snapshot.get("version") or 0):
            raise AgentLoopError("turn.finalize used a stale World version")
        grounded = arguments.get("grounded_receipts") or []
        if not isinstance(grounded, list):
            raise AgentLoopError("grounded_receipts must be an array")
        unknown = [value for value in grounded if value not in turn.receipts]
        if unknown:
            raise AgentLoopError(f"turn.finalize references unknown receipts: {', '.join(unknown)}")
        required_world_receipts = {
            receipt_id
            for receipt_id, receipt in turn.receipts.items()
            if receipt_id.startswith("world_") and receipt.get("changed")
        }
        if not required_world_receipts.issubset(set(grounded)):
            missing = sorted(required_world_receipts - set(grounded))
            raise AgentLoopError(f"turn.finalize omitted changed World receipts: {', '.join(missing)}")
        if turn.state_changed and turn.pending_shot is None:
            raise AgentLoopError(
                "the committed World changed; load image_generation and create the required image before finalize"
            )

        persist_context = bool(arguments.get("persist_context", True))
        if not persist_context and (turn.state_changed or turn.pending_shot is not None):
            raise AgentLoopError("non-persistent turns cannot change World or create images")

        output = AgentOutput(
            reply=reply,
            soul_candidate=arguments.get("soul_candidate"),
            persist_context=persist_context,
        )
        image_job = None
        if turn.pending_shot is not None:
            image_job = build_image_job(
                turn.character,
                reply,
                render_intent=turn.pending_render_intent,
                shot=turn.pending_shot,
                state_snapshot=turn.pending_snapshot,
            )
        return AgentLoopResult(
            output=output,
            state_snapshot=snapshot,
            state_changed=turn.state_changed,
            image_job=image_job,
            steps=steps,
            receipts=list(turn.receipts.values()),
        )


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorldOperationError(f"{field} must be a non-empty string")
    return value.strip()


def _exact_object(value: Any, field: str, required: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise WorldOperationError(f"{field} must be an object")
    keys = set(value)
    missing = sorted(required - keys)
    unknown = sorted(keys - required)
    if missing:
        raise WorldOperationError(f"{field} is missing required fields: {', '.join(missing)}")
    if unknown:
        raise WorldOperationError(f"{field} contains unknown fields: {', '.join(unknown)}")
    return value


def _validate_garment_category(category: str, slots: list[str]) -> None:
    allowed_by_slot = {
        "upper": {"underwear", "outerwear"},
        "lower": {"underwear", "outerwear"},
        "legwear": {"legwear"},
        "footwear": {"footwear"},
        "accessories": {"accessory"},
    }
    if category not in GARMENT_CATEGORIES:
        raise WorldOperationError(f"unsupported garment category: {category or '<empty>'}")
    invalid = [slot for slot in slots if category not in allowed_by_slot[slot]]
    if invalid:
        raise WorldOperationError(
            f"garment category {category} is invalid for slots: {', '.join(invalid)}"
        )


def _canonical_wardrobe(value: Any) -> dict[str, Any]:
    raw = _exact_object(value, "wardrobe", set(DEFAULT_SLOTS))
    wardrobe = empty_wardrobe()
    for slot in DEFAULT_SLOTS:
        entries = raw[slot]
        if not isinstance(entries, list):
            raise WorldOperationError(f"wardrobe.{slot} must be an array")
        if len(entries) > (6 if slot == "accessories" else 4):
            raise WorldOperationError(f"wardrobe.{slot} contains too many garments")
        for index, entry in enumerate(entries):
            garment = _exact_object(
                entry,
                f"wardrobe.{slot}[{index}]",
                {"id", "category", "tag"},
            )
            item_id = _required_text(garment["id"], f"wardrobe.{slot}[{index}].id")
            category = _required_text(
                garment["category"],
                f"wardrobe.{slot}[{index}].category",
            ).lower()
            tag = _required_text(garment["tag"], f"wardrobe.{slot}[{index}].tag")
            _validate_garment_category(category, [slot])
            existing = wardrobe["items"].get(item_id)
            if existing is None:
                existing = {"slots": [], "category": category, "tags": [tag]}
                wardrobe["items"][item_id] = existing
            elif existing["category"] != category or existing["tags"] != [tag]:
                raise WorldOperationError(
                    f"garment {item_id} must use identical category and tag in every occupied slot"
                )
            if slot in existing["slots"] or item_id in wardrobe["layers"][slot]:
                raise WorldOperationError(f"garment {item_id} is duplicated in wardrobe.{slot}")
            existing["slots"].append(slot)
            wardrobe["layers"][slot].append(item_id)
    return wardrobe


def _canonical_wear_garment(value: Any) -> dict[str, Any]:
    garment = _exact_object(
        value,
        "garment",
        {"id", "category", "tag", "slots", "position"},
    )
    item_id = _required_text(garment["id"], "garment.id")
    category = _required_text(garment["category"], "garment.category").lower()
    tag = _required_text(garment["tag"], "garment.tag")
    raw_slots = garment["slots"]
    if not isinstance(raw_slots, list) or not 1 <= len(raw_slots) <= 2:
        raise WorldOperationError("garment.slots must contain one or two slots")
    slots = [str(slot or "").strip().lower() for slot in raw_slots]
    if len(set(slots)) != len(slots) or any(slot not in DEFAULT_SLOTS for slot in slots):
        raise WorldOperationError("garment.slots contains duplicate or unsupported slots")
    _validate_garment_category(category, slots)
    position = str(garment["position"] or "").strip().lower()
    if position not in {"innermost", "outermost"}:
        raise WorldOperationError("garment.position must be innermost or outermost")
    return {
        "id": item_id,
        "slots": slots,
        "category": category,
        "tags": [tag],
        "position": position,
    }


def _canonical_scene(value: Any) -> dict[str, Any]:
    scene = _exact_object(
        value,
        "scene",
        {"story_time", "location", "visual_environment"},
    )
    story_time = _required_text(scene["story_time"], "scene.story_time")
    location = _required_text(scene["location"], "scene.location")
    details = scene["visual_environment"]
    if not isinstance(details, list) or len(details) > 3:
        raise WorldOperationError("scene.visual_environment must be an array with at most three items")
    visual_environment = [
        _required_text(item, f"scene.visual_environment[{index}]").lower()
        for index, item in enumerate(details)
    ]
    normalized_visual = [" ".join(item.split()) for item in visual_environment]
    if len(set(normalized_visual)) != len(normalized_visual):
        raise WorldOperationError("scene.visual_environment must not contain duplicates")
    return {
        "story_time": story_time,
        "location": location,
        "visual_environment": normalized_visual,
    }


def _read_image_skill() -> str:
    path = settings.config_dir / "skills" / "image_generation" / "SKILL.md"
    if not path.exists():
        raise AgentLoopError("image_generation Skill is not installed")
    return path.read_text(encoding="utf-8")


def _active_skill_prompt(active_skills: set[str]) -> str:
    if "image_generation" not in active_skills:
        return ""
    skill = _read_image_skill()
    knowledge_path = settings.config_dir / "knowledge" / "visual_prompting.md"
    knowledge = knowledge_path.read_text(encoding="utf-8") if knowledge_path.exists() else ""
    return f"{skill}\n\n---\n\n{knowledge}" if knowledge else skill
