"""Deterministic capability dispatch around one immutable Momo reply."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from ..models.schemas import AgentOutput


CapabilityPhase = Literal[
    "pre_reply",
    "post_reply_commit",
    "post_commit_async",
    "autonomous",
]


@dataclass(frozen=True)
class CapabilityManifest:
    name: str
    phase: CapabilityPhase
    blocking: bool
    failure_policy: str
    description: str


CAPABILITY_MANIFESTS = {
    "world": CapabilityManifest(
        "world", "post_reply_commit", True, "fail_turn",
        "根据固定回复对账并原子提交 World",
    ),
    "history": CapabilityManifest(
        "history", "post_reply_commit", True, "fail_turn",
        "持久化下一轮所需的权威文本历史",
    ),
    "image": CapabilityManifest(
        "image", "post_commit_async", False, "report_and_continue",
        "根据 Momo 的 image_intent 和冻结 World 创建图片",
    ),
    "soul": CapabilityManifest(
        "soul", "post_commit_async", False, "log_and_continue",
        "审核低频稳定人格变化候选",
    ),
    "memory": CapabilityManifest(
        "memory", "post_commit_async", False, "log_and_continue",
        "按配置周期审计长期记忆",
    ),
}


@dataclass(frozen=True)
class CommitPhaseResult:
    world_snapshot: dict[str, Any]
    world_changed: bool
    scene_changed: bool
    image_requested: bool


class CapabilityRuntime:
    """Run the mandatory commit barrier without continuing an Agent tool loop."""

    def __init__(self, world_projector):
        self.world_projector = world_projector

    async def commit_reply(
        self,
        *,
        character: str,
        interaction_mode: str,
        reply: AgentOutput,
        image_enabled: bool,
        established_world: dict[str, Any] | None = None,
    ) -> CommitPhaseResult:
        if established_world is None:
            projection = await self.world_projector.project_and_commit(
                character=character,
                action=reply.action,
                speech=reply.speech,
                interaction_mode=interaction_mode,
            )
            snapshot = projection.state_snapshot
            changed = projection.changed
            scene_changed = projection.scene_changed
        else:
            snapshot = established_world
            changed = True
            scene_changed = (
                interaction_mode.startswith("initial_scene")
                or interaction_mode == "scene_transition"
            )

        requested = bool(
            image_enabled
            and (reply.image_intent is True or scene_changed)
        )
        return CommitPhaseResult(
            world_snapshot=snapshot,
            world_changed=changed,
            scene_changed=scene_changed,
            image_requested=requested,
        )
