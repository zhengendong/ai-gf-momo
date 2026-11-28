"""Deterministic capability dispatch around one immutable Momo reply."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from ..models.schemas import AgentOutput

logger = logging.getLogger(__name__)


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


POST_COMMIT_CAPABILITY_MANIFESTS = {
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
        "推进独立回合计数，并仅在达到配置周期时调度记忆或 Soul 审计",
    ),
}


CapabilityContext = Mapping[str, Any]
CapabilityPredicate = Callable[[CapabilityContext], bool]
CapabilityHandler = Callable[[CapabilityContext], Awaitable[None]]


@dataclass(frozen=True)
class RegisteredCapability:
    manifest: CapabilityManifest
    enabled: CapabilityPredicate
    handler: CapabilityHandler


class CapabilityRegistry:
    """Schedule registered optional capabilities by their declared runtime phase."""

    def __init__(self):
        self._entries: dict[str, RegisteredCapability] = {}

    def register(
        self,
        manifest: CapabilityManifest,
        *,
        enabled: CapabilityPredicate,
        handler: CapabilityHandler,
    ) -> None:
        if manifest.name in self._entries:
            raise ValueError(f"capability already registered: {manifest.name}")
        self._entries[manifest.name] = RegisteredCapability(
            manifest=manifest,
            enabled=enabled,
            handler=handler,
        )

    def manifests(self, phase: CapabilityPhase | None = None) -> tuple[CapabilityManifest, ...]:
        return tuple(
            entry.manifest
            for entry in self._entries.values()
            if phase is None or entry.manifest.phase == phase
        )

    def schedule_phase(
        self,
        phase: CapabilityPhase,
        context: CapabilityContext,
        *,
        scheduler: Callable[..., Any],
        character: str,
    ) -> tuple[str, ...]:
        scheduled: list[str] = []
        for entry in self._entries.values():
            manifest = entry.manifest
            if manifest.phase != phase or not entry.enabled(context):
                continue
            if manifest.blocking:
                raise ValueError(
                    f"blocking capability cannot be scheduled asynchronously: {manifest.name}"
                )
            scheduler(self._run(entry, context), character=character)
            scheduled.append(manifest.name)
        return tuple(scheduled)

    @staticmethod
    async def _run(entry: RegisteredCapability, context: CapabilityContext) -> None:
        try:
            await entry.handler(context)
        except Exception as exc:
            logger.error(
                "Background capability failed: name=%s policy=%s error=%s",
                entry.manifest.name,
                entry.manifest.failure_policy,
                exc,
                exc_info=True,
            )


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
        track_world: bool = True,
    ) -> CommitPhaseResult:
        if not track_world:
            from .state import capture_state_snapshot

            snapshot = capture_state_snapshot(character)
            changed = False
            scene_changed = False
        elif established_world is None:
            projection = await self.world_projector.project_and_commit(
                character=character,
                reply=reply.reply,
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
