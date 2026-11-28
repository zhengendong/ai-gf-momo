"""Verify the pure-text World pause and next-scene rebuild lifecycle."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.api.routes import SettingsUpdate, update_settings
from backend.config import settings
from backend.core.background_tasks import bg_tasks
from backend.core.runtime import AgentRuntime
from backend.core.state import read_state_snapshot
from backend.core.characters import reset_character_memory
from backend.services.world_tracking import story_started, world_tracking_state
from scripts.runtime_conversation_probe import (
    CHARACTER,
    CapturingSender,
    FakeComfy,
    FakeLLM,
    setup_temp_app,
)


async def settle_background_tasks() -> None:
    if bg_tasks.active_count:
        await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)


async def main() -> None:
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_world_toggle_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            config_path = root / "config" / "settings.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["context"]["history_turns_before_compression"] = 50
            config["context"]["history_turns_to_keep"] = 20
            config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

            assert world_tracking_state(CHARACTER)["status"] == "active"
            disabled = await update_settings(SettingsUpdate(world_tracking={"enabled": False}))
            assert disabled["world_tracking"]["enabled"] is False
            assert world_tracking_state(CHARACTER)["status"] == "paused"

            paused_llm = FakeLLM([{
                "tool": "reply_publish",
                "arguments": {
                    "reply": "她靠着沙发坐下，抬眼继续听你说话。" + "\n\n" + "好，你继续说，我在听。",
                    "soul_candidate": None,
                },
            }])
            paused_sender = CapturingSender()
            paused_runtime = AgentRuntime(paused_llm, FakeComfy(), paused_sender)
            await paused_runtime.push_current_state("world_paused", CHARACTER)
            before = read_state_snapshot(CHARACTER)
            await paused_runtime.handle_message("world_paused", CHARACTER, "我们只聊天吧")
            await settle_background_tasks()
            after = read_state_snapshot(CHARACTER)
            assert len(paused_llm.calls) == 1
            assert paused_llm.calls[0]["returned_tool"] == "reply_publish"
            request = json.dumps(paused_llm.calls[0]["messages"], ensure_ascii=False)
            assert "World Observation" not in request
            assert "status.md（本轮开始时的客观视觉事实）" not in request
            schema = paused_llm.calls[0]["tools"][0]["function"]["parameters"]
            assert "image_intent" not in schema["properties"]
            assert after == before
            paused_state = json.loads(next(
                chunk.content for chunk in reversed(paused_sender.chunks)
                if chunk.type == "state_update"
            ))
            assert paused_state["world_tracking"]["status"] == "paused"
            assert paused_state["status"] == {}
            assert not any(chunk.type == "image_status" and chunk.content == "directing" for chunk in paused_sender.chunks)

            enabled = await update_settings(SettingsUpdate(world_tracking={"enabled": True}))
            assert enabled["world_tracking"]["revision"] == disabled["world_tracking"]["revision"] + 1
            assert world_tracking_state(CHARACTER)["status"] == "awaiting_rebuild"

            awaiting_llm = FakeLLM([{
                "tool": "reply_publish",
                "arguments": {
                    "reply": "她轻轻点头，仍靠在沙发边听着。" + "\n\n" + "这一段先慢慢说，不急着换地方。",
                    "soul_candidate": None,
                },
            }])
            awaiting_runtime = AgentRuntime(awaiting_llm, FakeComfy(), CapturingSender())
            await awaiting_runtime.handle_message("world_awaiting", CHARACTER, "再聊一会儿")
            await settle_background_tasks()
            assert len(awaiting_llm.calls) == 1
            assert world_tracking_state(CHARACTER)["status"] == "awaiting_rebuild"

            rebuild_llm = FakeLLM([
                {"tool": "world_project", "arguments": {
                    "expected_version": 0,
                    "wardrobe": {
                        "upper": [{"id": "coat", "category": "outerwear", "tag": "beige_coat"}],
                        "lower": [{"id": "skirt", "category": "outerwear", "tag": "brown_skirt"}],
                        "legwear": [{"id": "tights", "category": "legwear", "tag": "black_tights"}],
                        "footwear": [{"id": "boots", "category": "footwear", "tag": "brown_boots"}],
                        "accessories": [],
                    },
                    "scene": {
                        "story_time": "next morning",
                        "location": "quiet cafe",
                        "visual_environment": ["quiet cafe", "soft morning sunlight"],
                    },
                }},
                {"tool": "reply_publish", "arguments": {
                    "reply": "她穿着米色外套坐在咖啡馆窗边，把热饮推到你面前。" + "\n\n" + "新的一幕就从这里开始吧。",
                    "soul_candidate": None,
                    "image_intent": False,
                }},
                {"tool": "image_direct", "arguments": {
                    "render_intent": "展示新一幕的咖啡馆场景",
                    "camera": {"view": "medium_shot", "angle": "front_view", "pov": False},
                    "action": {"tags": ["sitting_at_table", "looking_at_viewer"], "text": None},
                }},
            ])
            rebuild_sender = CapturingSender()
            rebuild_runtime = AgentRuntime(rebuild_llm, FakeComfy(), rebuild_sender)
            await rebuild_runtime.handle_scene_transition("world_rebuild", CHARACTER, mode="auto")
            await settle_background_tasks()
            assert [call["returned_tool"] for call in rebuild_llm.calls] == [
                "world_project", "reply_publish", "image_direct",
            ]
            world_request = json.dumps(rebuild_llm.calls[0]["messages"], ensure_ascii=False)
            assert "旧 World 已失效" in world_request
            assert world_tracking_state(CHARACTER)["status"] == "active"
            rebuilt = read_state_snapshot(CHARACTER)
            assert rebuilt["scene"]["location"] == "quiet cafe"
            assert any(chunk.type == "image" for chunk in rebuild_sender.chunks)

            # A pure-text first turn starts the story without initializing World;
            # the next message must therefore not trigger another opening.
            await update_settings(SettingsUpdate(world_tracking={"enabled": False}))
            reset_character_memory(CHARACTER)
            opening_llm = FakeLLM([{
                "tool": "reply_publish",
                "arguments": {
                    "reply": "她在安静的房间里抬起头，认真回应你的第一句话。" + "\n\n" + "故事就从我们现在的对话开始。",
                    "soul_candidate": None,
                },
            }])
            opening_runtime = AgentRuntime(opening_llm, FakeComfy(), CapturingSender())
            await opening_runtime.handle_message("world_text_opening", CHARACTER, "你好")
            await settle_background_tasks()
            assert story_started(CHARACTER) is True
            assert read_state_snapshot(CHARACTER)["initialized"] is False
            assert world_tracking_state(CHARACTER)["status"] == "paused"
            assert len(opening_llm.calls) == 1
            opening_request = json.dumps(opening_llm.calls[0]["messages"], ensure_ascii=False)
            assert "当前交互：构建初始场景" in opening_request
            print("world tracking toggle probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
