"""Agent-driven capability continuation after an immutable reply is published."""

from __future__ import annotations

import json
import logging
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from .compressor import estimate_tokens
from .memory_policy import context_settings
from ..models.schemas import AgentOutput
from ..tools.agent_tools import (
    image_skip_tool_schema,
    image_request_tool_schema,
    memory_propose_tool_schema,
    skill_load_tool_schema,
    turn_complete_tool_schema,
    world_commit_tool_schema,
    world_no_change_tool_schema,
)
from .memory_proposals import queue_memory_proposal
from .world import inspect_world

logger = logging.getLogger(__name__)


class CapabilityRuntimeError(RuntimeError):
    pass


@dataclass(frozen=True)
class CapabilityManifest:
    name: str
    blocking: bool
    background: bool
    description: str


@dataclass
class CapabilityReceipt:
    tool: str
    success: bool
    content: dict[str, Any]


@dataclass
class TurnSession:
    character: str
    interaction_mode: str
    user_message: str
    reply: AgentOutput
    image_enabled: bool
    world_reconciled: bool = False
    world_snapshot: dict[str, Any] | None = None
    turn_id: str = field(default_factory=lambda: f"turn_{uuid4().hex}")
    reply_id: str = field(default_factory=lambda: f"reply_{uuid4().hex}")
    image_requested: bool = False
    image_reason: str = ""
    image_skill_loaded: bool = False
    image_skipped: bool = False
    memory_proposal_ids: list[str] = field(default_factory=list)
    immediate_memory_review: bool = False
    completed: bool = False
    receipts: list[CapabilityReceipt] = field(default_factory=list)
    context_usage: dict[str, Any] | None = None

    @property
    def pending_obligations(self) -> list[str]:
        if not self.world_reconciled:
            return ["world_reconciliation"]
        if self.image_enabled and not (
            self.image_skill_loaded or self.image_skipped or self.image_requested
        ):
            return ["image_decision"]
        if self.image_skill_loaded and not self.image_requested:
            return ["image_request"]
        return []

    def execution_view(self) -> dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "reply_id": self.reply_id,
            "interaction_mode": self.interaction_mode,
            "fixed_reply": {
                "action": self.reply.action,
                "speech": self.reply.speech,
            },
            "current_world": inspect_world(self.character),
            "image_capability_available": self.image_enabled,
            "image_skill_loaded": self.image_skill_loaded,
            "image_requested": self.image_requested,
            "image_skipped": self.image_skipped,
            "memory_proposal_submitted": bool(self.memory_proposal_ids),
            "allowed_evidence_message_ids": ["current_turn", self.turn_id, self.reply_id],
            "pending_obligations": self.pending_obligations,
        }

    def continuation_view(self) -> dict[str, Any]:
        return {
            "state_version": (self.world_snapshot or {}).get("version"),
            "image_capability_available": self.image_enabled,
            "image_skill_loaded": self.image_skill_loaded,
            "image_requested": self.image_requested,
            "image_skipped": self.image_skipped,
            "memory_proposal_submitted": bool(self.memory_proposal_ids),
            "pending_obligations": self.pending_obligations,
        }


class CapabilityRegistry:
    """Expose valid tools for the current turn state and execute them."""

    manifests = {
        "world": CapabilityManifest("world", True, False, "World 对账与版本化提交"),
        "image": CapabilityManifest("image", False, True, "冻结回复与 World 后创建图片"),
        "memory": CapabilityManifest("memory", False, True, "提交重要长期记忆审核候选"),
        "turn": CapabilityManifest("turn", True, False, "校验义务并完成前台回合"),
    }

    def __init__(self, world_projector):
        self.world_projector = world_projector

    def tools_for(self, session: TurnSession) -> list[dict]:
        if not session.world_reconciled:
            return [world_commit_tool_schema(), world_no_change_tool_schema()]
        if session.image_enabled and not (
            session.image_skill_loaded or session.image_skipped or session.image_requested
        ):
            return [skill_load_tool_schema(), image_skip_tool_schema()]
        if session.image_skill_loaded and not session.image_requested:
            return [image_request_tool_schema()]
        tools = []
        if not session.memory_proposal_ids:
            tools.append(memory_propose_tool_schema())
        tools.append(turn_complete_tool_schema())
        return tools

    async def execute(
        self,
        session: TurnSession,
        tool: str,
        arguments: dict[str, Any],
    ) -> CapabilityReceipt:
        try:
            if tool == "world_commit":
                if session.world_reconciled:
                    raise ValueError("World has already been reconciled")
                if arguments.get("wardrobe") is None and arguments.get("scene") is None:
                    raise ValueError("world_commit requires a persistent change; use world_no_change")
                result = self.world_projector.commit_capability(
                    character=session.character,
                    arguments=arguments,
                    interaction_mode=session.interaction_mode,
                )
                session.world_reconciled = True
                session.world_snapshot = result.state_snapshot
                content = {
                    "changed": result.changed,
                    "state_version": result.state_snapshot.get("version"),
                    "observation": inspect_world(session.character),
                }
            elif tool == "world_no_change":
                current = inspect_world(session.character)
                if int(arguments.get("expected_version", -1)) != int(current.get("version") or 0):
                    raise ValueError("World version conflict")
                session.world_reconciled = True
                session.world_snapshot = self.world_projector.capture_current(session.character)
                content = {
                    "changed": False,
                    "state_version": current.get("version"),
                    "observation": current,
                }
            elif tool == "skill_load":
                if not session.world_reconciled:
                    raise ValueError("skill_load requires World reconciliation")
                if not session.image_enabled:
                    raise ValueError("image capability is disabled")
                if str(arguments.get("name") or "").strip() != "image_generation":
                    raise ValueError("unknown skill")
                session.image_skill_loaded = True
                content = {
                    "loaded": True,
                    "skill": "image_generation",
                    "loaded_instructions": _read_image_skill(),
                    "tools_enabled": ["image_request"],
                }
            elif tool == "image_skip":
                if not session.world_reconciled:
                    raise ValueError("image_skip requires World reconciliation")
                if not session.image_enabled:
                    raise ValueError("image capability is disabled")
                session.image_skipped = True
                content = {
                    "skipped": True,
                    "reason": str(arguments.get("reason") or "").strip(),
                }
            elif tool == "image_request":
                if not session.world_reconciled:
                    raise ValueError("image_request requires World reconciliation")
                if not session.image_enabled:
                    raise ValueError("image capability is disabled")
                if not session.image_skill_loaded:
                    raise ValueError("image_request requires skill_load(image_generation)")
                version = int((session.world_snapshot or {}).get("version") or 0)
                if int(arguments.get("state_version", -1)) != version:
                    raise ValueError("image_request state_version is stale")
                session.image_requested = True
                session.image_reason = str(arguments.get("reason") or "").strip()
                content = {
                    "queued": True,
                    "reply_id": session.reply_id,
                    "state_version": version,
                    "background": True,
                }
            elif tool == "memory_propose":
                evidence = (
                    f"[用户] {session.user_message}\n"
                    f"[动作] {session.reply.action}\n"
                    f"[台词] {session.reply.speech or ''}"
                )
                record = queue_memory_proposal(
                    session.character,
                    turn_id=session.turn_id,
                    current_evidence=evidence,
                    arguments=arguments,
                    allowed_evidence_ids={"current_turn", session.turn_id, session.reply_id},
                )
                session.memory_proposal_ids.append(record["proposal_id"])
                session.immediate_memory_review = record.get("review") == "immediate"
                content = {
                    "queued": True,
                    "proposal_id": record["proposal_id"],
                    "review": record.get("review"),
                    "background": True,
                }
            elif tool == "turn_complete":
                if session.pending_obligations:
                    raise ValueError(
                        "pending obligations: " + ", ".join(session.pending_obligations)
                    )
                session.completed = True
                content = {
                    "completed": True,
                    "reply_id": session.reply_id,
                    "state_version": (session.world_snapshot or {}).get("version"),
                    "background_jobs": {
                        "image": session.image_requested,
                        "memory": bool(session.memory_proposal_ids),
                        "soul": bool(session.reply.soul_candidate),
                    },
                }
            else:
                raise ValueError(f"capability tool is unavailable: {tool}")
            receipt = CapabilityReceipt(tool=tool, success=True, content=content)
        except Exception as exc:
            receipt = CapabilityReceipt(
                tool=tool,
                success=False,
                content={"error": str(exc), "pending_obligations": session.pending_obligations},
            )
        session.receipts.append(receipt)
        return receipt


class CapabilityAgent:
    """Continue the same Momo tool chain after reply publication."""

    def __init__(self, llm_client, registry: CapabilityRegistry):
        self.llm = llm_client
        self.registry = registry

    async def run(
        self,
        session: TurnSession,
        *,
        messages: list[dict[str, Any]],
        reply_call_id: str,
        max_steps: int = 7,
    ) -> TurnSession:
        messages = deepcopy(messages)
        messages.append({
            "role": "tool",
            "tool_call_id": reply_call_id,
            "content": json.dumps({
                "success": True,
                "published": True,
                "immutable_reply": {
                    "action": session.reply.action,
                    "speech": session.reply.speech,
                },
                "current_turn": session.execution_view(),
            }, ensure_ascii=False),
        })
        repaired_format = False
        for step in range(1, max_steps + 1):
            tools = self.registry.tools_for(session)
            session.context_usage = self._measure_context(messages, tools)
            message = await self.llm.tool_call(
                messages=messages,
                tools=tools,
                temperature=0.0,
                max_tokens=2048,
            )
            try:
                tool, arguments, call_id = _parse_capability_call(message)
            except Exception as exc:
                if repaired_format:
                    raise CapabilityRuntimeError(str(exc)) from exc
                repaired_format = True
                messages.append({
                    "role": "user",
                    "content": f"上次能力调用格式无效：{exc}。只调用一个当前注册工具。",
                })
                continue
            allowed = {item["function"]["name"] for item in tools}
            if tool not in allowed:
                receipt = CapabilityReceipt(
                    tool=tool,
                    success=False,
                    content={"error": "tool is not available in the current turn state"},
                )
                session.receipts.append(receipt)
            else:
                receipt = await self.registry.execute(session, tool, arguments)
            messages.append(deepcopy(message))
            messages.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps({
                    "success": receipt.success,
                    **receipt.content,
                    "turn_state": session.continuation_view(),
                }, ensure_ascii=False),
            })
            logger.info(
                "Capability step: character=%s step=%s tool=%s success=%s",
                session.character,
                step,
                tool,
                receipt.success,
            )
            if session.completed:
                return session
        raise CapabilityRuntimeError(
            "capability step limit exhausted; pending=" + ",".join(session.pending_obligations)
        )

    @staticmethod
    def _measure_context(messages: list[dict], tools: list[dict]) -> dict[str, Any]:
        cfg = context_settings()
        used_tokens = estimate_tokens(json.dumps(
            {"messages": messages, "tools": tools}, ensure_ascii=False,
        ))
        max_tokens = int(cfg["max_tokens"])
        if used_tokens > max_tokens:
            raise CapabilityRuntimeError(
                f"estimated capability context {used_tokens} exceeds configured ceiling {max_tokens}"
            )
        return {
            "used_tokens": used_tokens,
            "max_tokens": max_tokens,
            "ratio": round(used_tokens / max_tokens, 4) if max_tokens else 0.0,
            "compress_at": float(cfg["compress_at"]),
            "compact_to_tokens": int(max_tokens * float(cfg["compress_at"])),
            "estimated": True,
            "phase": "capability",
        }


def _parse_capability_call(message: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    if not isinstance(message, dict):
        raise CapabilityRuntimeError("model message must be an object")
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or len(calls) != 1:
        raise CapabilityRuntimeError("model must call exactly one capability tool")
    call = calls[0]
    function = call.get("function") if isinstance(call, dict) else None
    if not isinstance(function, dict):
        raise CapabilityRuntimeError("tool call function is missing")
    tool = str(function.get("name") or "").strip()
    call_id = str(call.get("id") or "").strip()
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        arguments = json.loads(arguments)
    if not tool or not call_id or not isinstance(arguments, dict):
        raise CapabilityRuntimeError("tool call name, id or arguments are invalid")
    return tool, arguments, call_id


def _read_image_skill() -> str:
    from ..config import settings

    path = settings.config_dir / "skills" / "image_generation" / "SKILL.md"
    if not path.exists():
        raise CapabilityRuntimeError("image_generation Skill is not installed")
    return path.read_text(encoding="utf-8").strip()
