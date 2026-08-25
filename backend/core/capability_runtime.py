"""Deterministic capability dispatch around one immutable Momo reply."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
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
    decision_policy_file: str | None = None
    executor_prompt_files: tuple[str, ...] = ()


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
        decision_policy_file="capabilities/image_generation_decision.md",
        executor_prompt_files=(
            "image_prompting_agent.md",
            "knowledge/visual_prompting.md",
        ),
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


def capability_decision_context(*names: str) -> str:
    """Return only the short decision policy needed by the primary agent."""
    from ..config import settings

    parts: list[str] = []
    for name in names:
        manifest = CAPABILITY_MANIFESTS[name]
        if not manifest.decision_policy_file:
            continue
        path = Path(settings.config_dir) / manifest.decision_policy_file
        if path.exists():
            parts.append(path.read_text(encoding="utf-8").strip())
    return "\n\n---\n\n".join(part for part in parts if part)


def capability_executor_prompt(name: str) -> str:
    """Load detailed instructions only in the capability executor's own call."""
    from ..config import settings

    manifest = CAPABILITY_MANIFESTS[name]
    parts = []
    for relative_path in manifest.executor_prompt_files:
        path = Path(settings.config_dir) / relative_path
        if path.exists():
            parts.append(path.read_text(encoding="utf-8").strip())
    return "\n\n---\n\n".join(part for part in parts if part)


@dataclass(frozen=True)
class CommitPhaseResult:
    world_snapshot: dict[str, Any]
    world_changed: bool
    image_requested: bool
    image_reason: str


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
        else:
            snapshot = established_world
            changed = True

        intent = reply.image_intent if image_enabled else None
        requested = bool(intent and intent.requested)
        return CommitPhaseResult(
            world_snapshot=snapshot,
            world_changed=changed,
            image_requested=requested,
            image_reason=(intent.reason or "") if intent else "",
        )
