"""Agent runtime orchestration."""

import asyncio
import json
import logging
import time
from typing import Protocol
from uuid import uuid4

from ..services.image_pipeline import ImagePipeline
from ..agents.memory import MemoryAgent
from ..agents.momo import MomoAgent, MomoOutputError
from ..agents.world_projector import WorldProjector
from ..agents.image_director import ImageDirectionError, ImageDirector
from ..agents.soul import SoulAgent, soul_needs_migration
from ..config import settings
from ..core.chat_history import (
    append_chat_pair,
    append_initial_scene,
    append_scene_transition,
    ensure_chat_archive,
    read_chat_history,
)
from ..core.characters import get_profile, list_characters, normalize_initial_scene, reset_character_memory
from ..core.context import (
    append_daily_memory,
    assemble_momo_prompt,
    get_character_name,
    get_user_pet_name,
)
from ..core.memory_policy import (
    apply_vector_backfill,
    bump_turn_and_due_targets,
    commit_background_update,
    commit_context_compression,
    context_turn_progress,
    clear_in_progress_flags,
    BackgroundUpdatePlan,
    ContextCompressionPlan,
    initialize_vector_cursor_for_existing_index,
    load_runtime_state,
    long_term_backfill_needed,
    mark_long_term_backfill_complete,
    mark_condense_failed,
    memory_settings,
    prepare_background_update,
    prepare_context_compression,
    prepare_context_window,
    prepare_vector_backfill,
    record_context_usage,
    recall_vector_context,
    retract_turn_vector,
    reset_condense_counter,
)
from ..core.compressor import estimate_tokens
from ..core.capability_runtime import (
    CapabilityRegistry,
    CapabilityRuntime,
    POST_COMMIT_CAPABILITY_MANIFESTS,
)
from ..core.background_tasks import bg_tasks
from ..services.llm import LLMServiceError
from ..services.generation_settings import image_generation_enabled
from ..core.state import capture_state_snapshot, is_state_initialized, restore_world_snapshot
from ..core.turn_revisions import (
    TurnRevisionError,
    capture_turn_checkpoint,
    commit_turn_checkpoint,
    invalidate_turn_checkpoint,
    latest_turn_revision_state,
    record_managed_memory_state,
    reinstate_turn,
    retract_latest_turn,
    snapshot_completed_state,
)
from ..services.world_tracking import (
    mark_story_started,
    read_story_runtime,
    restore_story_runtime,
    story_started,
    world_tracking_state,
)
from ..models.schemas import StreamChunk
from ..tools.agent_tools import momo_reply_tool_schemas, world_projection_tool_schema

logger = logging.getLogger(__name__)

MAX_HISTORY_TURNS = 20

SCENE_TRANSITION_BASE = (
    "根据当前剧情、人物关系和已经发生的事件，自然推进到合理的下一幕。"
    "选择合适的时间、地点和情境，并根据新场景决定角色是否需要换装；"
    "需要换装时自然明确本幕实际穿着，合理时也可以保持原穿着。"
    "直接输出已经发生的下一幕，可以是纯情景叙述，也可以包含角色动作和台词，"
    "不要解释设计过程。"
)

INITIAL_SCENE_BASE = (
    "根据角色身份、性格、人物关系和初始场景构想，构建故事真正开始时的第一幕。"
    "必须自然且明确地建立虚拟故事的时间或时间段、具体地点与环境、角色当前实际穿着，"
    "以及角色正在进行的动作或所处状态。穿着必须清楚到能判断上身、下身、腿部和鞋子；"
    "没有对应衣物时也要自然表达实际裸露或赤足。直接输出已经发生的故事开场，不要解释设计过程。"
)


def _has_memory_update(value) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def estimate_initial_context_tokens(
    system_prompt: str,
    prepared_prompt: str,
    interaction_mode: str,
    *,
    image_enabled: bool = False,
) -> int:
    """Estimate the complete first Momo request, including native tool schemas."""
    establishes_world_first = (
        interaction_mode.startswith("initial_scene")
        or interaction_mode == "scene_transition"
    )
    tools = (
        [world_projection_tool_schema(
            initializing=interaction_mode.startswith("initial_scene"),
            establishment=True,
        )]
        if establishes_world_first
        else momo_reply_tool_schemas(
            interaction_mode=interaction_mode,
            image_enabled=image_enabled,
        )
    )
    messages = [{"role": "system", "content": system_prompt}]
    messages.append({"role": "user", "content": prepared_prompt})
    request_text = json.dumps(
        {
            "messages": messages,
            "tools": tools,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return estimate_tokens(request_text)


def build_scene_transition_instruction(mode: str, concept: str = "") -> str:
    normalized_mode = str(mode or "auto").strip().lower()
    idea = str(concept or "").strip()
    if normalized_mode not in {"auto", "manual"}:
        raise ValueError("场景切换模式无效，请重试。")
    if normalized_mode == "manual" and not idea:
        raise ValueError("请先填写下一幕构想。")
    if len(idea) > 2000:
        raise ValueError("下一幕构想不能超过 2000 个字符。")
    if normalized_mode == "manual":
        return f"{SCENE_TRANSITION_BASE}\n\n用户对下一幕的构想：{idea}"
    return SCENE_TRANSITION_BASE


def build_initial_scene_instruction(
    concept: str = "",
    opening_mode: str = "character_first",
    first_user_message: str = "",
) -> str:
    mode = str(opening_mode or "character_first").strip().lower()
    if mode not in {"character_first", "player_first"}:
        raise ValueError("初始场景开场模式无效")
    idea = str(concept or "").strip()
    first_message = str(first_user_message or "").strip()
    if len(idea) > 4000:
        raise ValueError("初始场景构想不能超过 4000 个字符")

    parts = [INITIAL_SCENE_BASE]
    if idea:
        parts.append(
            "玩家保存的初始场景事实构想如下。把其中明确的设定视为开场事实，"
            "但不要机械复刻过去的措辞、旁白、动作或服饰描述细节；每次都可以自然地重新组织表达。"
        )
        parts.append(f"初始场景事实构想：{idea}")
    else:
        parts.append("玩家没有预设初始场景；请依据角色设定和双方关系自主设计自然、具体的故事开场。")

    if first_message:
        parts.append(
            "玩家已经发出了故事中的第一条消息。先建立开场背景，再让角色自然回应这条消息；"
            "不得把它改写成系统指令。"
        )
        parts.append(f"玩家第一条消息：{first_message}")
    elif mode == "character_first":
        parts.append("由角色主动开始互动；背景建立后必须包含符合角色身份和关系的自然开场白。")
    else:
        parts.append("由玩家先开口；只渲染背景、角色穿着、动作和所处状态，不让角色主动说话。")
    return "\n\n".join(parts)


class ChunkSender(Protocol):
    async def send_chunk(
        self,
        session_id: str,
        chunk: StreamChunk,
        character: str | None = None,
    ):
        ...


class AgentRuntime:
    """Coordinate one websocket message through chat, state, memory and tools."""

    def __init__(self, llm_service, comfyui_service, sender: ChunkSender):
        self.sender = sender
        self.momo_agent = MomoAgent(llm_service)
        self.world_projector = WorldProjector(llm_service)
        self.capability_runtime = CapabilityRuntime(self.world_projector)
        self.image_director = ImageDirector(llm_service)
        self.memory_agent = MemoryAgent(llm_service)
        self.soul_agent = SoulAgent(llm_service)
        self.image_pipeline = ImagePipeline(comfyui_service, sender)
        self.chat_history_buffer: dict[tuple[str, str], list[str]] = {}
        self._character_locks: dict[str, asyncio.Lock] = {}
        self._memory_locks: dict[str, asyncio.Lock] = {}
        self._soul_locks: dict[str, asyncio.Lock] = {}
        self._image_locks: dict[str, asyncio.Lock] = {}
        self._vector_flush_pending: set[str] = set()
        self._long_term_backfill_pending: set[str] = set()
        self.post_commit_capabilities = CapabilityRegistry()
        self._register_post_commit_capabilities()
        self._ensure_chat_archives()
        self._recover_stale_background_flags()

    def _ensure_chat_archives(self) -> None:
        """Bootstrap each existing role's permanent archive from retained history."""
        for character in list_characters():
            try:
                ensure_chat_archive(character)
                initialize_vector_cursor_for_existing_index(character)
            except Exception as exc:
                logger.error("Chat archive bootstrap failed for %s: %s", character, exc)

    def _register_post_commit_capabilities(self) -> None:
        manifests = POST_COMMIT_CAPABILITY_MANIFESTS
        self.post_commit_capabilities.register(
            manifests["image"],
            enabled=lambda context: bool(context["commit_result"].image_requested),
            handler=lambda context: self._async_image_capability(
                context["session_id"],
                context["character"],
                context["output"].reply,
                context["commit_result"].world_snapshot,
                context.get("turn_id", ""),
            ),
        )
        self.post_commit_capabilities.register(
            manifests["soul"],
            enabled=lambda context: bool(context.get("soul_candidate")),
            handler=lambda context: self._async_evaluate_soul_candidate(
                context["session_id"],
                context["character"],
                context["soul_candidate"],
                context["user_content"],
                context["output"].reply,
            ),
        )
        self.post_commit_capabilities.register(
            manifests["memory"],
            enabled=lambda context: True,
            handler=lambda context: self._async_bump_and_schedule_condense(
                context["session_id"],
                context["character"],
            ),
        )

    def _recover_stale_background_flags(self) -> None:
        """Clear in-progress flags left by cancelled/crashed background refreshes.

        Without this, a cancelled condense task can leave its flag set and silently
        block every future auto refresh while manual refreshes keep working. Runs
        once at startup for every existing character.
        """
        for character in list_characters():
            try:
                clear_in_progress_flags(character, target="all")
            except Exception as exc:
                logger.warning(
                    "Stale background flag recovery failed for %s: %s",
                    character,
                    exc,
                )

    def clear_session(self, session_id: str):
        for key in list(self.chat_history_buffer):
            if key[0] == session_id:
                self.chat_history_buffer.pop(key, None)

    def clear_character_cache(self, character: str):
        for key in list(self.chat_history_buffer):
            if key[1] == character:
                self.chat_history_buffer.pop(key, None)

    async def reset_character_records(self, character: str) -> None:
        """Serialize a destructive reset after this character's file writers finish."""
        character_lock = self._character_locks.setdefault(character, asyncio.Lock())
        async with character_lock:
            await bg_tasks.wait_for_character(character)
            memory_lock = self._memory_locks.setdefault(character, asyncio.Lock())
            soul_lock = self._soul_locks.setdefault(character, asyncio.Lock())
            async with memory_lock:
                async with soul_lock:
                    self.clear_character_cache(character)
                    self._vector_flush_pending.discard(character)
                    await asyncio.to_thread(reset_character_memory, character)
                    self.momo_agent.reload_system_prompt(character)

    async def delete_latest_turn(self, session_id: str, character: str) -> dict:
        """Retract the latest committed chat pair and all owned projections."""
        lock = self._character_locks.setdefault(character, asyncio.Lock())
        async with lock:
            await bg_tasks.wait_for_character(character)
            memory_lock = self._memory_locks.setdefault(character, asyncio.Lock())
            soul_lock = self._soul_locks.setdefault(character, asyncio.Lock())
            image_lock = self._image_locks.setdefault(character, asyncio.Lock())
            async with memory_lock:
                async with soul_lock:
                    async with image_lock:
                        retracted = await asyncio.to_thread(retract_latest_turn, character)
                        from ..api.image import retract_turn_images

                        await asyncio.to_thread(
                            retract_turn_images,
                            character,
                            retracted["turn_id"],
                        )
                        await asyncio.to_thread(
                            retract_turn_vector,
                            character,
                            retracted["turn_id"],
                        )
                        await asyncio.to_thread(invalidate_turn_checkpoint, character)
            self.clear_character_cache(character)
            self.momo_agent.reload_system_prompt(character)
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="turn_retracted",
                    content=json.dumps({
                        "turn_id": retracted["turn_id"],
                        "message_ids": retracted["related_message_ids"],
                    }, ensure_ascii=False),
                ),
                character=character,
            )
            await self.push_current_state(session_id, character)
            return retracted

    async def regenerate_latest_turn(self, session_id: str, character: str) -> None:
        """Retract the latest pair, regenerate it, and reinstate on any failure."""
        lock = self._character_locks.setdefault(character, asyncio.Lock())
        async with lock:
            await bg_tasks.wait_for_character(character)
            completed = await asyncio.to_thread(snapshot_completed_state, character)
            memory_lock = self._memory_locks.setdefault(character, asyncio.Lock())
            soul_lock = self._soul_locks.setdefault(character, asyncio.Lock())
            image_lock = self._image_locks.setdefault(character, asyncio.Lock())
            removed_images = []
            async with memory_lock:
                async with soul_lock:
                    async with image_lock:
                        retracted = await asyncio.to_thread(retract_latest_turn, character)
                        from ..api.image import retract_turn_images

                        removed_images = await asyncio.to_thread(
                            retract_turn_images,
                            character,
                            retracted["turn_id"],
                        )
                        await asyncio.to_thread(
                            retract_turn_vector,
                            character,
                            retracted["turn_id"],
                        )
            self.clear_character_cache(character)
            self.momo_agent.reload_system_prompt(character)
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="turn_retracted",
                    content=json.dumps({
                        "turn_id": retracted["turn_id"],
                        "message_ids": retracted["related_message_ids"],
                        "regenerating": True,
                    }, ensure_ascii=False),
                ),
                character=character,
            )
            try:
                await self._handle_message(
                    session_id,
                    character,
                    retracted["user_text"],
                    interaction_mode="chat",
                    raise_on_error=True,
                )
            except Exception:
                # A partially committed replacement must not remain active.
                try:
                    replacement = await asyncio.to_thread(retract_latest_turn, character)
                    await asyncio.to_thread(invalidate_turn_checkpoint, character)
                    logger.info(
                        "Retracted failed replacement turn for %s: %s",
                        character,
                        replacement.get("turn_id"),
                    )
                except TurnRevisionError:
                    pass
                async with memory_lock:
                    async with soul_lock:
                        async with image_lock:
                            await asyncio.to_thread(
                                reinstate_turn,
                                character,
                                retracted,
                                completed,
                            )
                            from ..api.image import reinstate_turn_images

                            await asyncio.to_thread(
                                reinstate_turn_images,
                                character,
                                removed_images,
                            )
                self.clear_character_cache(character)
                self.momo_agent.reload_system_prompt(character)
                await self.sender.send_chunk(
                    session_id,
                    StreamChunk(type="history_reload", content="regeneration_failed"),
                    character=character,
                )
                await self.push_current_state(session_id, character)
                self.schedule_memory_backfill(session_id, character)
                raise

    async def handle_message(self, session_id: str, character: str, content: str):
        """Serialize decisions and state commits for the same character."""
        lock = self._character_locks.setdefault(character, asyncio.Lock())
        async with lock:
            if not story_started(character):
                initial_scene = normalize_initial_scene(get_profile(character).get("initial_scene"))
                instruction = build_initial_scene_instruction(
                    initial_scene["concept"],
                    opening_mode="player_first",
                    first_user_message=content,
                )
                await self._handle_message(
                    session_id,
                    character,
                    instruction,
                    interaction_mode="initial_scene_with_user",
                    interaction_summary=content,
                    persisted_user_message=content,
                )
            else:
                await self._handle_message(session_id, character, content)

    async def handle_initial_scene(self, session_id: str, character: str):
        """Build the saved opening template without changing it."""
        lock = self._character_locks.setdefault(character, asyncio.Lock())
        async with lock:
            if story_started(character):
                raise ValueError("当前故事已经开始；初始场景设置将在下次清空记录后生效。")
            initial_scene = normalize_initial_scene(get_profile(character).get("initial_scene"))
            instruction = build_initial_scene_instruction(
                initial_scene["concept"],
                opening_mode=initial_scene["opening_mode"],
            )
            await self._handle_message(
                session_id,
                character,
                instruction,
                interaction_mode=f"initial_scene_{initial_scene['opening_mode']}",
                interaction_summary="构建初始场景",
            )

    async def handle_scene_transition(
        self,
        session_id: str,
        character: str,
        mode: str = "auto",
        concept: str = "",
    ):
        """Advance the story through the same capability runtime as chat."""
        instruction = build_scene_transition_instruction(mode, concept)
        lock = self._character_locks.setdefault(character, asyncio.Lock())
        async with lock:
            await self._handle_message(
                session_id,
                character,
                instruction,
                interaction_mode="scene_transition",
                interaction_summary=(
                    f"下一幕构想：{str(concept).strip()}"
                    if str(mode).strip().lower() == "manual"
                    else "自动推进下一幕"
                ),
            )

    async def _handle_message(
        self,
        session_id: str,
        character: str,
        content: str,
        *,
        interaction_mode: str = "chat",
        interaction_summary: str = "",
        persisted_user_message: str = "",
        raise_on_error: bool = False,
    ):
        started_at = time.perf_counter()
        char = character
        char_name = get_character_name(char)
        user_label = get_user_pet_name(char) or "用户"
        buffer_key = (session_id, char)
        stage = "context"
        turn_opening_snapshot = capture_state_snapshot(char)
        turn_opening_story_runtime = read_story_runtime(char)
        turn_id = uuid4().hex if interaction_mode == "chat" else ""
        turn_checkpoint = (
            capture_turn_checkpoint(
                char,
                turn_id,
                content,
                world_before=turn_opening_snapshot,
                story_before=turn_opening_story_runtime,
            )
            if interaction_mode == "chat"
            else None
        )
        established_world = False
        reply_delivered = False
        tracking = world_tracking_state(char)
        turn_world_active = tracking["status"] == "active"
        establishes_world_first = bool(
            tracking["configured_enabled"]
            and (
                interaction_mode.startswith("initial_scene")
                or interaction_mode == "scene_transition"
            )
        )
        turn_image_generation_enabled = bool(
            image_generation_enabled()
            and (turn_world_active or establishes_world_first)
        )
        logger.info(
            "Runtime turn admitted: character=%s world_tracking=%s image_generation_enabled=%s",
            char,
            tracking["status"],
            turn_image_generation_enabled,
        )

        try:
            await self.sender.send_chunk(
                session_id,
                StreamChunk(type="status_update", content="正在准备对话上下文..."),
                character=char,
            )
            history = self.chat_history_buffer.get(buffer_key, [])
            persisted_history = read_chat_history(char, repair=False)
            recent_context = "\n".join(history[-6:])
            if not recent_context:
                persisted = persisted_history[-6:]
                recent_context = "\n".join(
                    str(item.get("content") or "") for item in persisted
                )
            base_prompt = content
            system_prompt = self.momo_agent.system_prompt(char)
            context_started = time.perf_counter()
            routing_content = persisted_user_message or content
            recalled_memories = recall_vector_context(char, routing_content)

            context_window = await prepare_context_window(
                self.momo_agent.llm,
                char,
                char_name,
                user_label,
                base_prompt,
                system_prompt,
                all_messages=persisted_history,
            )

            stage = "context"
            summary = context_window.summary
            chat_history = context_window.chat_history
            if not chat_history and history and not persisted_history:
                chat_history = "\n".join(history[-MAX_HISTORY_TURNS:])
            prepared_prompt = assemble_momo_prompt(
                char,
                content,
                chat_history=chat_history,
                conversation_summary=summary,
                recalled_memories=recalled_memories,
                interaction_mode=interaction_mode,
                world_available=turn_world_active,
                world_establishment_required=establishes_world_first,
            )
            logger.info(
                "Runtime context ready: character=%s elapsed=%.3fs history_chars=%s",
                char,
                time.perf_counter() - context_started,
                len(chat_history or ""),
            )

            projection = None
            if establishes_world_first:
                stage = "world_establishment"
                establishment_label = (
                    "正在构建故事开场的时间、地点与穿着..."
                    if interaction_mode.startswith("initial_scene")
                    else "正在规划下一幕的时间、地点与穿着..."
                )
                await self.sender.send_chunk(
                    session_id,
                    StreamChunk(type="status_update", content=establishment_label),
                    character=char,
                )
                establishment_started = time.perf_counter()
                projection = await self.world_projector.establish_and_commit(
                    character=char,
                    narrative_system_prompt=self.momo_agent.scene_system_prompt(char),
                    narrative_context=prepared_prompt,
                    interaction_mode=interaction_mode,
                    rebuild_from_scratch=tracking["status"] == "awaiting_rebuild",
                )
                established_world = True
                mark_story_started(
                    char,
                    world_active=True,
                    world_revision=tracking["revision"],
                )
                logger.info(
                    "Runtime World establishment done: character=%s elapsed=%.3fs version=%s",
                    char,
                    time.perf_counter() - establishment_started,
                    projection.state_snapshot.get("version"),
                )
                await self.push_current_state(session_id, char)
                await self.sender.send_chunk(
                    session_id,
                    StreamChunk(type="status_update", content="场景已建立，正在生成角色回复..."),
                    character=char,
                )
                prepared_prompt = assemble_momo_prompt(
                    char,
                    content,
                    chat_history=chat_history,
                    conversation_summary=summary,
                    recalled_memories=recalled_memories,
                    interaction_mode=interaction_mode,
                    scene_world_established=True,
                    world_available=True,
                    world_establishment_required=True,
                )
            else:
                await self.sender.send_chunk(
                    session_id,
                    StreamChunk(type="status_update", content="上下文已准备，正在生成角色回复..."),
                    character=char,
                )

            stage = "momo_response"
            llm_started = time.perf_counter()
            response_result = await self.momo_agent.respond(
                character=char,
                interaction_mode=interaction_mode,
                prompt=prepared_prompt,
                image_enabled=turn_image_generation_enabled,
                on_context_usage=lambda usage: self._publish_context_usage(
                    session_id, char, usage
                ),
            )
            output = response_result.output
            context_usage = response_result.context_usage
            logger.info(
                "Runtime reply ready: character=%s elapsed=%.3fs context_estimate=%s tokens",
                char,
                time.perf_counter() - llm_started,
                context_usage.get("used_tokens", 0),
            )
            stage = "reply_delivery"
            if interaction_mode.startswith("initial_scene"):
                await self.sender.send_chunk(
                    session_id,
                    StreamChunk(type="scene_divider", content="故事开始"),
                    character=char,
                )
            elif interaction_mode == "scene_transition":
                await self.sender.send_chunk(
                    session_id,
                    StreamChunk(type="scene_divider", content="新场景"),
                    character=char,
                )

            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="reply",
                    content=json.dumps({
                        "reply": output.reply,
                        "turn_id": turn_id or None,
                    }, ensure_ascii=False),
                ),
                character=char,
            )
            reply_delivered = True

            stage = "world_sync"
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="turn_stage",
                    content=json.dumps({
                        "phase": "world_sync",
                        "label": (
                            "回复已显示，正在更新剧情状态..."
                            if turn_world_active and not establishes_world_first
                            else "回复已显示，正在保存对话..."
                        ),
                        "blocking": True,
                    }, ensure_ascii=False),
                ),
                character=char,
            )
            commit_started = time.perf_counter()
            commit_result = await self.capability_runtime.commit_reply(
                character=char,
                interaction_mode=interaction_mode,
                reply=output,
                image_enabled=turn_image_generation_enabled,
                established_world=(projection.state_snapshot if projection else None),
                track_world=turn_world_active or establishes_world_first,
            )
            logger.info(
                "Runtime commit phase done: character=%s elapsed=%.3fs world_changed=%s image=%s",
                char,
                time.perf_counter() - commit_started,
                commit_result.world_changed,
                commit_result.image_requested,
            )
            if int(commit_result.world_snapshot.get("version") or 0) != int(
                turn_opening_snapshot.get("version") or 0
            ):
                await self.push_current_state(session_id, char)

            if not commit_result.image_requested:
                await self.sender.send_chunk(
                    session_id,
                    StreamChunk(type="image_status", content="done"),
                    character=char,
                )

            soul_candidate = (
                None
                if interaction_mode == "scene_transition" or interaction_mode.startswith("initial_scene")
                else output.soul_candidate
            )
            persisted_user_text = interaction_summary or content
            if interaction_mode.startswith("initial_scene"):
                history_task = bg_tasks.schedule(
                    self._async_append_initial_scene(
                        char,
                        output.reply,
                        persisted_user_message,
                    ),
                    character=char,
                )
            elif interaction_mode == "scene_transition":
                history_task = bg_tasks.schedule(
                    self._async_append_scene_transition(char, output.reply),
                    character=char,
                )
            else:
                history_task = bg_tasks.schedule(
                    self._async_append_chat_history(
                        char,
                        content,
                        output.reply,
                        turn_id=turn_id,
                    ),
                    character=char,
                )

            if interaction_mode == "chat":
                history.append(f"{user_label}：{content}")
            elif interaction_mode == "initial_scene_with_user" and persisted_user_message:
                history.append(f"{user_label}：{persisted_user_message}")
            history.append(f"{char_name}：{output.reply}")
            self.chat_history_buffer[buffer_key] = history[-MAX_HISTORY_TURNS:]

            # Chat history is part of the next turn's authoritative context,
            # not a low-priority memory reflection. Keep the reply fast, then
            # make this small write durable before releasing the character.
            stage = "history_persistence"
            persisted_messages = await history_task

            story_before_commit = read_story_runtime(char)
            story_after_commit = mark_story_started(
                char,
                world_active=turn_world_active or establishes_world_first,
                world_revision=tracking["revision"],
            )
            if story_after_commit != story_before_commit:
                await self.push_current_state(session_id, char)

            compression_label = (
                "回复与剧情状态已完成；后台任务将继续运行。"
                if turn_world_active or establishes_world_first
                else "对话已保存，可以继续发送。"
            )
            compression_plan = await asyncio.to_thread(
                prepare_context_compression,
                char,
                char_name,
                user_label,
            )
            if compression_plan is not None:
                stage = "context_compression"
                compression_label = await self._run_context_compression_barrier(
                    session_id,
                    char,
                    compression_plan,
                    (
                        "回复与剧情状态已完成，正在压缩较早的对话上下文..."
                        if turn_world_active or establishes_world_first
                        else "对话已保存，正在压缩较早的对话上下文..."
                    ),
                )

            if interaction_mode == "chat" and turn_checkpoint is not None:
                await asyncio.to_thread(
                    commit_turn_checkpoint,
                    turn_checkpoint,
                    persisted_messages,
                )
            else:
                await asyncio.to_thread(invalidate_turn_checkpoint, char)

            await self.push_turn_revision_state(session_id, char)

            await self.push_context_progress(session_id, char)

            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="turn_stage",
                    content=json.dumps({
                        "phase": "state_ready",
                        "label": compression_label,
                        "blocking": False,
                    }, ensure_ascii=False),
                ),
                character=char,
            )

            await self.sender.send_chunk(
                session_id,
                StreamChunk(type="done", done=True),
                character=char,
            )

            # Everything below is post-commit asynchronous work. It may update
            # the UI independently, but never holds the next conversational turn.
            scheduled_capabilities = self.post_commit_capabilities.schedule_phase(
                "post_commit_async",
                {
                    "session_id": session_id,
                    "character": char,
                    "output": output,
                    "commit_result": commit_result,
                    "soul_candidate": soul_candidate,
                    "user_content": content,
                    "turn_id": turn_id,
                },
                scheduler=bg_tasks.schedule,
                character=char,
            )
            logger.info(
                "Post-commit capabilities scheduled: character=%s capabilities=%s",
                char,
                ",".join(scheduled_capabilities) or "none",
            )
            bg_tasks.schedule(
                self._async_append_daily(
                    char,
                    persisted_user_text,
                    output.reply,
                    None,
                    interaction_mode=interaction_mode,
                ),
                character=char,
            )
            if memory_settings().get("vector_memory_enabled", False):
                self._schedule_vector_index(session_id, char)
            logger.info(
                "Runtime turn done: character=%s total=%.3fs",
                char,
                time.perf_counter() - started_at,
            )

        except Exception as e:
            if established_world and not reply_delivered:
                try:
                    restore_world_snapshot(char, turn_opening_snapshot)
                    restore_story_runtime(char, turn_opening_story_runtime)
                    await self.push_current_state(session_id, char)
                except Exception as rollback_error:
                    logger.critical(
                        "World establishment rollback failed for %s: %s",
                        char,
                        rollback_error,
                        exc_info=True,
                    )
            logger.error(
                "Message handling failed for %s at stage=%s: %s",
                char,
                stage,
                e,
                exc_info=True,
            )
            stage_messages = {
                "context": "上下文准备失败，请重新发送。",
                "context_compression": "回复与剧情状态已完成，但上下文压缩失败；完整历史仍然保留。",
                "world_establishment": (
                    "故事开场构建失败，World 已恢复为未开场状态；请重试。"
                    if interaction_mode.startswith("initial_scene")
                    else "下一幕构建失败，World 已恢复到转场前状态；请重试。"
                ),
                "world_sync": "回复已显示，但剧情状态更新失败；请重试本轮剧情操作。",
                "history_persistence": "回复与剧情状态已完成，但聊天记录保存失败；请先重试或检查存储。",
                "momo_response": (
                    self._initial_scene_error_message(e)
                    if interaction_mode.startswith("initial_scene")
                    else self._momo_error_message(e)
                ),
                "reply_delivery": "本轮回复发送失败，请重新发送。",
                "image_direction": "回复与剧情状态已经完成，但本轮画面设计失败。",
            }
            await self._send_turn_error(
                session_id,
                char,
                stage_messages.get(stage, "本轮处理失败，请重新发送。"),
            )
            if raise_on_error:
                raise

    @staticmethod
    def _momo_error_message(error: Exception) -> str:
        """Return a precise, safe user-facing reason for a Momo-stage failure."""
        code = getattr(error, "code", "")
        messages = {
            "content_blocked": "本轮内容被当前模型的安全策略拒绝，请调整内容或切换模型后重试。",
            "rate_limited": "模型服务当前限流，请稍后再试。",
            "request_timed_out": "模型服务响应超时，请稍后重试。",
            "connection_failed": "无法连接模型服务，请检查网络或模型接口配置。",
            "authentication_failed": "模型接口鉴权失败，请检查模型配置和密钥。",
            "provider_unavailable": "模型服务暂时不可用，请稍后重试。",
            "context_rejected": "当前模型服务拒绝了本轮上下文长度；这是模型自身窗口限制。请降低对话压缩触发轮数或切换更大上下文模型。",
            "request_rejected": "模型接口拒绝了本次请求，请检查模型配置后重试。",
            "provider_response_invalid": "模型服务返回了异常响应，请稍后重试。",
            "output_format_invalid": "模型回复格式异常，请重新发送。",
        }
        if isinstance(error, (LLMServiceError, MomoOutputError)):
            return messages.get(code, "模型服务发生未知异常，请重新发送。")
        return "角色回复生成失败，请重新发送。"

    @staticmethod
    def _initial_scene_error_message(error: Exception) -> str:
        """Explain an initialization failure without exposing model output."""
        detail = str(error or "").lower()
        if any(token in detail for token in ("expecting value", "json", "output must be")):
            return "初始场景的 Agent 工具回复格式异常，已保持未开场状态；请重试。"
        if any(token in detail for token in ("完整服饰槽位", "明确角色实际穿着", "明确时间和地点")):
            return "初始场景缺少完整穿着或时间地点，已保持未开场状态；请重试。"
        return "初始场景 World 事务校验失败，已保持未开场状态；请重试。"

    async def refresh_memory(self, session_id: str, character: str, target: str = "all"):
        label = self._condense_target_label(target)
        await self.sender.send_chunk(
            session_id,
            StreamChunk(
                type="status_update",
                content=(
                    "正在重新评估 Soul..."
                    if target == "soul"
                    else f"正在沉淀{label}..."
                ),
            ),
            character=character,
        )
        result = await self._condense_memory(character, trigger="manual", target=target)
        await self._notify_memory_updated(session_id, character, result)
        if result:
            changed = []
            if result.get("soul"):
                changed.append("soul")
            if result.get("long_term"):
                changed.append("long_term")
            changed_label = "、".join(changed) if changed else label
            target_results = [
                item
                for item in (
                    result.get("long_term_result"),
                    result.get("soul_result"),
                )
                if isinstance(item, dict)
            ]
            reasons = [
                item.get("reason")
                for item in target_results
                if item.get("reason")
            ]
            reason = result.get("reason")
            if not reason and reasons and len(reasons) == len(target_results):
                if all(item == "no_new_messages" for item in reasons):
                    reason = "no_new_messages"
                elif all(item in {"unchanged", "no_new_messages"} for item in reasons):
                    reason = "unchanged"
            if changed:
                content = (
                    "Soul 重新评估完成：已更新人格与关系立场。"
                    if target == "soul"
                    else f"{label}沉淀完成：已更新 {changed_label}。"
                )
            elif reason == "no_new_messages":
                content = f"{label}已是最新状态：没有尚未复核的对话。"
            elif reason == "unchanged":
                content = f"{label}复核完成：没有需要沉淀的稳定变化。"
            else:
                content = f"{label}刷新失败：模型没有返回有效结果。"
        else:
            content = f"{label}刷新失败。"
        await self.sender.send_chunk(
            session_id,
            StreamChunk(type="status_update", content=content),
            character=character,
        )
        await self.sender.send_chunk(
            session_id,
            StreamChunk(type="text", content=content),
            character=character,
        )

    async def push_current_state(self, session_id: str, character: str):
        try:
            from ..core.state import read_status

            tracking = world_tracking_state(character)
            status_content = read_status(character) if tracking["effective"] else ""
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="state_update",
                    content=json.dumps({
                        "character": character,
                        "story_started": tracking["story_started"],
                        "initialized": is_state_initialized(character),
                        "world_tracking": {
                            "configured_enabled": tracking["configured_enabled"],
                            "status": tracking["status"],
                            "effective": tracking["effective"],
                        },
                        "status": self._parse_status_sections(status_content, character),
                    }, ensure_ascii=False),
                ),
                character=character,
            )
            await self.push_context_progress(session_id, character)
            await self.push_turn_revision_state(session_id, character)
            state = await asyncio.to_thread(load_runtime_state, character)
            usage = state.get("last_context_usage")
            if isinstance(usage, dict) and isinstance(usage.get("used_tokens"), int):
                await self.sender.send_chunk(
                    session_id,
                    StreamChunk(
                        type="context_usage",
                        content=json.dumps(usage, ensure_ascii=False),
                    ),
                    character=character,
                )
        except Exception as e:
            logger.error("Push state failed for %s: %s", character, e)

    async def push_turn_revision_state(self, session_id: str, character: str):
        try:
            revision = await asyncio.to_thread(latest_turn_revision_state, character)
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="turn_revision_state",
                    content=json.dumps(revision, ensure_ascii=False),
                ),
                character=character,
            )
        except Exception as e:
            logger.error("Push turn revision state failed for %s: %s", character, e)

    async def _publish_context_usage(
        self,
        session_id: str,
        character: str,
        usage: dict,
    ) -> None:
        saved = await asyncio.to_thread(
            record_context_usage,
            character,
            int(usage.get("used_tokens") or 0),
        )
        await self.sender.send_chunk(
            session_id,
            StreamChunk(type="context_usage", content=json.dumps(saved, ensure_ascii=False)),
            character=character,
        )

    async def push_context_progress(self, session_id: str, character: str):
        try:
            progress = await asyncio.to_thread(context_turn_progress, character)
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="context_progress",
                    content=json.dumps(progress, ensure_ascii=False),
                ),
                character=character,
            )
        except Exception as e:
            logger.error("Push context progress failed for %s: %s", character, e)

    async def maintain_overdue_context(self, session_id: str, character: str):
        """Catch up stored history that already exceeds the configured turn trigger."""
        character_lock = self._character_locks.setdefault(character, asyncio.Lock())
        async with character_lock:
            plan = await asyncio.to_thread(
                prepare_context_compression,
                character,
                get_character_name(character),
                get_user_pet_name(character),
            )
            if plan is None:
                return
            completion_label = await self._run_context_compression_barrier(
                session_id,
                character,
                plan,
                "已有对话达到压缩条件，正在整理较早的上下文...",
            )
            await self.push_context_progress(session_id, character)
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="turn_stage",
                    content=json.dumps({
                        "phase": "state_ready",
                        "label": completion_label,
                        "blocking": False,
                    }, ensure_ascii=False),
                ),
                character=character,
            )

    async def _run_context_compression_barrier(
        self,
        session_id: str,
        character: str,
        plan: ContextCompressionPlan,
        start_label: str,
    ) -> str:
        await self.sender.send_chunk(
            session_id,
            StreamChunk(
                type="turn_stage",
                content=json.dumps({
                    "phase": "context_compression",
                    "label": start_label,
                    "blocking": True,
                }, ensure_ascii=False),
            ),
            character=character,
        )
        try:
            committed = await self._compress_context_plan(plan)
        except Exception as compression_error:
            committed = False
            logger.error("Context compression failed for %s: %s", character, compression_error)
        if committed:
            logger.info(
                "Context summary advanced for %s by %s messages",
                character,
                plan.message_count,
            )
            return "上下文压缩完成，可以继续发送。"
        logger.warning("Context summary was not advanced for %s", character)
        return "较早对话压缩未完成，完整历史已保留；可以继续发送。"

    def reload_system_prompt(self, character: str | None = None):
        self.momo_agent.reload_system_prompt(character)

    async def _send_turn_error(self, session_id: str, character: str, message: str):
        """Report a system failure without impersonating the role or persisting chat."""
        await self.sender.send_chunk(
            session_id,
            StreamChunk(type="status_update", content=message),
            character=character,
        )
        await self.sender.send_chunk(
            session_id,
            StreamChunk(type="done", done=True),
            character=character,
        )

    async def _async_bump_and_schedule_condense(
        self,
        session_id: str,
        character: str,
        after_history: asyncio.Task | None = None,
    ):
        try:
            if after_history is not None:
                await after_history
            due_condense_targets = await asyncio.to_thread(
                bump_turn_and_due_targets,
                character,
            )
            if due_condense_targets:
                target = "all" if len(due_condense_targets) > 1 else due_condense_targets[0]
                logger.info(
                    "Background refresh scheduled: character=%s targets=%s target=%s",
                    character,
                    ",".join(due_condense_targets),
                    target,
                )
                bg_tasks.schedule(
                    self._async_condense_memory(
                        session_id,
                        character,
                        trigger="turn_interval",
                        target=target,
                    ),
                    character=character,
                )
        except Exception as e:
            logger.error("Turn counter update failed for %s: %s", character, e)

    async def _async_evaluate_soul_candidate(
        self,
        session_id: str,
        character: str,
        candidate: str,
        user_message: str,
        reply: str,
    ):
        try:
            lock = self._soul_locks.setdefault(character, asyncio.Lock())
            async with lock:
                result = await self.soul_agent.evaluate_candidate(
                    character,
                    candidate,
                    user_message,
                    reply,
                )
            logger.info("Soul candidate processed for %s: %s", character, result)
            if result.get("written"):
                await self._notify_memory_updated(session_id, character, result)
        except Exception as e:
            logger.error("Soul candidate processing failed for %s: %s", character, e)

    async def _async_image_capability(
        self,
        session_id: str,
        character: str,
        reply: str,
        state_snapshot: dict,
        turn_id: str = "",
    ):
        """Run image direction and ComfyUI entirely after state_ready."""
        lock = self._image_locks.setdefault(character, asyncio.Lock())
        async with lock:
            await self._run_image_capability(
                session_id,
                character,
                reply,
                state_snapshot,
                turn_id,
            )

    async def _run_image_capability(
        self,
        session_id: str,
        character: str,
        reply: str,
        state_snapshot: dict,
        turn_id: str = "",
    ):
        try:
            await self.sender.send_chunk(
                session_id,
                StreamChunk(type="image_status", content="directing"),
                character=character,
            )
            image_job = await self.image_director.create_job(
                character=character,
                reply=reply,
                state_snapshot=state_snapshot,
                turn_id=turn_id,
            )
            await self.image_pipeline.generate_job(session_id, image_job)
        except ImageDirectionError as exc:
            logger.error("Background image direction failed for %s: %s", character, exc)
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="image_status",
                    content="error",
                    message="画面设计失败：模型没有返回完整的镜头参数，请重试。",
                ),
                character=character,
            )
        except Exception as exc:
            logger.error("Background image capability failed for %s: %s", character, exc)
            await self.sender.send_chunk(
                session_id,
                StreamChunk(
                    type="image_status",
                    content="error",
                    message="图片任务准备失败，请重试。",
                ),
                character=character,
            )

    async def _async_append_daily(
        self,
        character: str,
        user_msg: str,
        reply: str,
        render_intent: str | None = None,
        interaction_mode: str = "chat",
    ):
        try:
            user_label = get_user_pet_name(character)
            char_name = get_character_name(character)
            if interaction_mode.startswith("initial_scene"):
                content = f"### 故事开始：\n{user_msg}\n\n### 开场：\n{reply}"
            elif interaction_mode == "scene_transition":
                content = f"### 场景切换：\n{user_msg}\n\n### 新场景：\n{reply}"
            else:
                content = f"### {user_label}说：\n{user_msg}\n\n### {char_name}说：\n{reply}"
            if render_intent:
                content += f"\n\n### 画面意图：\n{render_intent}"
            await asyncio.to_thread(append_daily_memory, character, content)
        except Exception as e:
            logger.error("Append daily memory failed for %s: %s", character, e)

    async def _async_append_chat_history(
        self,
        character: str,
        user_msg: str,
        reply: str,
        *,
        turn_id: str,
    ):
        try:
            return await asyncio.to_thread(
                append_chat_pair,
                character,
                user_msg,
                reply,
                turn_id=turn_id,
            )
        except Exception as e:
            logger.error("Append chat_history failed for %s: %s", character, e)
            raise

    async def _async_append_scene_transition(
        self, character: str, reply: str,
    ):
        try:
            await asyncio.to_thread(append_scene_transition, character, reply)
        except Exception as e:
            logger.error("Append scene transition failed for %s: %s", character, e)
            raise

    async def _async_append_initial_scene(
        self,
        character: str,
        reply: str,
        user_message: str = "",
    ):
        try:
            await asyncio.to_thread(
                append_initial_scene,
                character,
                reply,
                user_message,
            )
        except Exception as e:
            logger.error("Append initial scene failed for %s: %s", character, e)
            raise

    def _schedule_vector_index(self, session_id: str, character: str):
        if character in self._vector_flush_pending:
            return
        self._vector_flush_pending.add(character)
        bg_tasks.schedule(
            self._async_sync_vector_archive(session_id, character),
            character=character,
        )

    def schedule_memory_backfill(self, session_id: str, character: str) -> tuple[str, ...]:
        """Resume optional archive consumers without blocking the chat lock."""
        cfg = memory_settings()
        scheduled: list[str] = []
        if cfg.get("vector_memory_enabled", False):
            self._schedule_vector_index(session_id, character)
            scheduled.append("vector")
        if (
            cfg.get("long_term_memory_enabled", False)
            and long_term_backfill_needed(character)
            and character not in self._long_term_backfill_pending
        ):
            self._long_term_backfill_pending.add(character)
            bg_tasks.schedule(
                self._async_sync_long_term_archive(session_id, character),
                character=character,
            )
            scheduled.append("long_term")
        return tuple(scheduled)

    async def _send_memory_sync_progress(
        self,
        session_id: str,
        character: str,
        target: str,
        status: str,
        remaining: int = 0,
    ) -> None:
        await self.sender.send_chunk(
            session_id,
            StreamChunk(
                type="memory_sync_progress",
                content=json.dumps({
                    "target": target,
                    "status": status,
                    "remaining": max(0, int(remaining)),
                }, ensure_ascii=False),
            ),
            character=character,
        )

    async def _async_sync_vector_archive(self, session_id: str, character: str):
        failed = False
        try:
            while memory_settings().get("vector_memory_enabled", False):
                plan = await asyncio.to_thread(prepare_vector_backfill, character)
                if plan is None:
                    await asyncio.to_thread(mark_long_term_backfill_complete, character)
                    await self._send_memory_sync_progress(
                        session_id, character, "vector", "complete", 0
                    )
                    break
                await self._send_memory_sync_progress(
                    session_id, character, "vector", "syncing", plan.remaining_turns
                )
                if not await asyncio.to_thread(apply_vector_backfill, plan):
                    failed = True
                    await self._send_memory_sync_progress(
                        session_id, character, "vector", "error", plan.remaining_turns
                    )
                    break
        except Exception as exc:
            failed = True
            logger.error("Vector archive sync failed for %s: %s", character, exc)
        finally:
            self._vector_flush_pending.discard(character)
            if not failed and memory_settings().get("vector_memory_enabled", False):
                plan = await asyncio.to_thread(prepare_vector_backfill, character)
                if plan is not None:
                    self._schedule_vector_index(session_id, character)

    async def _async_sync_long_term_archive(self, session_id: str, character: str):
        try:
            while memory_settings().get("long_term_memory_enabled", False):
                plan = await asyncio.to_thread(
                    prepare_background_update, character, "long_term"
                )
                if plan is None:
                    await self._send_memory_sync_progress(
                        session_id, character, "long_term", "complete", 0
                    )
                    break
                await self._send_memory_sync_progress(
                    session_id,
                    character,
                    "long_term",
                    "syncing",
                    plan.message_count,
                )
                result = await self._condense_memory(
                    character,
                    trigger="archive_backfill",
                    target="long_term",
                )
                if not self._background_refresh_completed(
                    result.get("long_term_result") if isinstance(result, dict) else None
                ):
                    await self._send_memory_sync_progress(
                        session_id,
                        character,
                        "long_term",
                        "error",
                        plan.message_count,
                    )
                    break
        except Exception as exc:
            logger.error("Long-term archive sync failed for %s: %s", character, exc)
        finally:
            self._long_term_backfill_pending.discard(character)

    async def _compress_context_plan(self, plan: ContextCompressionPlan) -> bool:
        """Compress and atomically commit one frozen slice."""
        from ..core.context import load_long_term

        long_term = (
            await asyncio.to_thread(load_long_term, plan.character)
            if memory_settings().get("long_term_memory_enabled", False)
            else ""
        )
        lock = self._memory_locks.setdefault(plan.character, asyncio.Lock())
        async with lock:
            summary = await self.memory_agent.compress_history(
                plan.old_summary,
                plan.turns_to_compress,
                plan.summary_max_tokens,
                long_term,
                world_tracking_state(plan.character)["effective"],
            )
        return await asyncio.to_thread(
            commit_context_compression,
            plan,
            summary,
        )

    async def _async_condense_memory(
        self,
        session_id: str,
        character: str,
        trigger: str = "manual",
        target: str = "all",
    ):
        result = await self._condense_memory(character, trigger=trigger, target=target)
        logger.info(
            "Background refresh finished: character=%s trigger=%s target=%s status=%s",
            character,
            trigger,
            target,
            self._background_refresh_status(result),
        )
        await self._notify_memory_updated(session_id, character, result)

    async def _condense_memory(self, character: str, trigger: str = "manual", target: str = "all"):
        normalized = self._normalize_background_target(target)
        result: dict = {}
        try:
            if normalized in ("long_term", "all"):
                if not memory_settings().get("long_term_memory_enabled", False):
                    memory_result = {
                        "written": False,
                        "reason": "disabled",
                    }
                    self._merge_background_result(
                        result,
                        "long_term",
                        memory_result,
                        singular=normalized == "long_term",
                    )
                    if normalized == "long_term":
                        return result
                else:
                    lock = self._memory_locks.setdefault(character, asyncio.Lock())
                    async with lock:
                        memory_plan = await asyncio.to_thread(
                            prepare_background_update,
                            character,
                            "long_term",
                        )
                        if memory_plan is None:
                            memory_result = {
                                "written": False,
                                "reason": "no_new_messages",
                            }
                        else:
                            memory_result = await self.memory_agent.condense(
                                character,
                                memory_plan.evidence,
                                target="long_term",
                            )
                            memory_result = await self._commit_refresh_result(
                                memory_plan,
                                memory_result,
                            )
                    self._merge_background_result(
                        result,
                        "long_term",
                        memory_result,
                        singular=normalized == "long_term",
                    )
                    if self._background_refresh_completed(memory_result):
                        reset_condense_counter(character, trigger=trigger, target="long_term")
                    else:
                        mark_condense_failed(
                            character,
                            trigger=trigger,
                            error=str(memory_result.get("reason") or "empty_result"),
                            target="long_term",
                        )
            if normalized in ("soul", "all"):
                lock = self._soul_locks.setdefault(character, asyncio.Lock())
                async with lock:
                    soul_plan = await asyncio.to_thread(
                        prepare_background_update,
                        character,
                        "soul",
                    )
                    if soul_plan is None:
                        needs_migration = await asyncio.to_thread(
                            soul_needs_migration,
                            character,
                        )
                        if needs_migration:
                            soul_result = await self.soul_agent.refresh(
                                character,
                                "（没有尚未复核的新对话；仅将当前旧版或内容过薄的 Soul 重新提炼为可指导主 Agent 的五段总结。）",
                            )
                        else:
                            soul_result = {
                                "written": False,
                                "reason": "no_new_messages",
                            }
                    else:
                        soul_result = await self.soul_agent.refresh(
                            character,
                            soul_plan.evidence,
                        )
                        soul_result = await self._commit_refresh_result(
                            soul_plan,
                            soul_result,
                        )
                self._merge_background_result(
                    result,
                    "soul",
                    soul_result,
                    singular=normalized == "soul",
                )
                if self._background_refresh_completed(soul_result):
                    reset_condense_counter(character, trigger=trigger, target="soul")
                else:
                    mark_condense_failed(
                        character,
                        trigger=trigger,
                        error=str(soul_result.get("reason") or "empty_result"),
                        target="soul",
                    )
            return result
        except asyncio.CancelledError:
            logger.warning(
                "Memory condensation cancelled for %s (target=%s)",
                character,
                normalized,
            )
            raise
        except Exception as e:
            mark_condense_failed(
                character,
                trigger=trigger,
                error=str(e),
                target=normalized,
            )
            logger.error("Memory condensation failed for %s: %s", character, e)
            return {}
        finally:
            # A cancelled or crashed refresh must never leave the in-progress
            # flag set, or every future auto refresh is silently skipped.
            clear_in_progress_flags(character, target=normalized)

    async def _commit_refresh_result(
        self,
        plan: BackgroundUpdatePlan,
        result: dict,
    ) -> dict:
        if not self._background_refresh_completed(result):
            return result
        committed = await asyncio.to_thread(commit_background_update, plan)
        if committed:
            return result
        stale_result = dict(result)
        stale_result.pop(plan.target, None)
        stale_result["written"] = False
        stale_result["reason"] = "stale_cursor"
        return stale_result

    @staticmethod
    def _merge_background_result(
        aggregate: dict,
        target: str,
        target_result: dict,
        *,
        singular: bool,
    ):
        aggregate[f"{target}_result"] = dict(target_result)
        if singular:
            aggregate.update(target_result)
        document = target_result.get(target)
        if isinstance(document, str) and document.strip():
            aggregate[target] = document

    @staticmethod
    def _background_refresh_completed(result: dict | None) -> bool:
        if not isinstance(result, dict):
            return False
        return bool(result.get("written")) or result.get("reason") in {
            "unchanged",
            "no_new_messages",
        }

    @staticmethod
    def _background_refresh_status(result: dict | None) -> str:
        """Compact status string for logs, without dumping memory documents."""
        if not isinstance(result, dict):
            return "empty"
        summaries = []
        for key in ("long_term", "soul"):
            sub = result.get(f"{key}_result")
            if isinstance(sub, dict):
                reason = sub.get("reason") or ("written" if sub.get("written") else "unknown")
                summaries.append(f"{key}={reason}")
        if not summaries:
            reason = result.get("reason") or ("written" if result.get("written") else "empty")
            summaries.append(f"status={reason}")
        return ",".join(summaries)

    @staticmethod
    def _normalize_background_target(target: str = "all") -> str:
        if target in ("long_term", "memory", "long-term", "longterm"):
            return "long_term"
        if target == "soul":
            return "soul"
        return "all"

    async def _notify_memory_updated(
        self,
        session_id: str,
        character: str,
        result: dict | None,
    ):
        """Tell the client to refresh memory documents without showing a chat/status message."""
        if not isinstance(result, dict):
            return
        targets = [
            name for name in ("long_term", "soul")
            if _has_memory_update(result.get(name))
        ]
        if not targets:
            return
        for target in targets:
            await asyncio.to_thread(
                record_managed_memory_state,
                character,
                "soul.md" if target == "soul" else "long_term.md",
            )
        # soul.md remains in Momo's cached system prompt. long_term.md is read
        # into the dynamic context on every turn and needs no cache invalidation.
        if "soul" in targets:
            self.momo_agent.reload_system_prompt(character)
        await self.sender.send_chunk(
            session_id,
            StreamChunk(type="memory_updated", content=",".join(targets)),
            character=character,
        )

    def _condense_target_label(self, target: str = "all") -> str:
        if target in ("long_term", "memory", "long-term", "longterm"):
            return "长期记忆"
        if target == "soul":
            return "Soul"
        return "记忆"

    def _parse_status_sections(self, content: str, character: str | None = None) -> dict:
        sections = self._parse_markdown_sections(content)

        if character:
            from ..core.state import _allowed_sections as _state_allowed
            allowed = _state_allowed(character)
        else:
            allowed = {"穿着", "场景细节"}
        return {k: v for k, v in sections.items() if k in allowed}

    def _parse_markdown_sections(self, content: str) -> dict:
        sections = {}
        current_title = None
        current_lines = []
        for line in content.split("\n"):
            if line.startswith("## "):
                if current_title:
                    sections[current_title] = "\n".join(current_lines).strip()
                current_title = line[3:].strip()
                current_lines = []
            elif line.startswith("# "):
                continue
            elif current_title:
                current_lines.append(line)
        if current_title:
            sections[current_title] = "\n".join(current_lines).strip()
        return sections


