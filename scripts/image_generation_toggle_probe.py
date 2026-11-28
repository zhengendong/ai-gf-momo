"""Verify the global image-generation capability toggle preserves World continuity."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.api.routes import SettingsUpdate, get_settings, update_settings
from backend.core.background_tasks import bg_tasks
from backend.core.capability_runtime import CapabilityRuntime
from backend.core.runtime import AgentRuntime
from backend.core.state import read_state_snapshot
from backend.models.schemas import AgentOutput
from backend.services.generation_settings import (
    image_generation_enabled,
    normalize_image_generation_settings,
)
from backend.tools.agent_tools import momo_reply_tool_schemas
from scripts.runtime_conversation_probe import (
    CHARACTER,
    CapturingSender,
    FakeComfy,
    FakeLLM,
    setup_temp_app,
)


async def main() -> None:
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_image_toggle_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            config_path = root / "config" / "settings.json"
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            assert image_generation_enabled() is True
            assert normalize_image_generation_settings(None) == {"enabled": True}
            assert (await get_settings())["image_generation"] == {"enabled": True}
            saved = await update_settings(
                SettingsUpdate(image_generation={"enabled": False})
            )
            assert saved["image_generation"] == {"enabled": False}
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            assert raw["image_generation"] == {"enabled": False}
            assert image_generation_enabled() is False

            class SceneChangingProjector:
                async def project_and_commit(self, **_kwargs):
                    return SimpleNamespace(
                        state_snapshot={"version": 1},
                        changed=True,
                        scene_changed=True,
                    )

            scene_reply = AgentOutput(
                reply="她已经来到新的阳台。" + "\n\n" + "我们换个地方说话。",
                soul_candidate=None,
                image_intent=False,
            )
            capability_runtime = CapabilityRuntime(SceneChangingProjector())
            disabled_scene = await capability_runtime.commit_reply(
                character=CHARACTER,
                interaction_mode="chat",
                reply=scene_reply,
                image_enabled=False,
            )
            assert disabled_scene.scene_changed is True
            assert disabled_scene.image_requested is False
            enabled_scene = await capability_runtime.commit_reply(
                character=CHARACTER,
                interaction_mode="chat",
                reply=scene_reply,
                image_enabled=True,
            )
            assert enabled_scene.image_requested is True

            disabled_tools = {
                item["function"]["name"]
                for item in momo_reply_tool_schemas()
            }
            assert "skill_load" not in disabled_tools
            assert "image_create" not in disabled_tools
            assert "image_cancel" not in disabled_tools

            llm = FakeLLM([
                {"tool": "reply_publish", "arguments": {
                    "reply": "她把白色长袜褪下放到床边，赤脚踩在地板上。" + "\n\n" + "已经脱好了。",
                    "soul_candidate": None,
                }},
                {"tool": "world_project", "arguments": {
                    "expected_version": 0,
                    "wardrobe": {
                        "upper": [{"id": "top", "category": "outerwear", "tag": "white_shirt"}],
                        "lower": [{"id": "skirt", "category": "outerwear", "tag": "black_pleated_skirt"}],
                        "legwear": [],
                        "footwear": [{"id": "shoes", "category": "footwear", "tag": "black_mary_jane_shoes"}],
                        "accessories": [],
                    },
                    "scene": None,
                }},
            ])
            sender = CapturingSender()
            runtime = AgentRuntime(llm, FakeComfy(), sender)
            await runtime.handle_message("toggle_probe", CHARACTER, "脱掉丝袜")
            if bg_tasks.active_count:
                await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)

            snapshot = read_state_snapshot(CHARACTER)
            assert snapshot["version"] == 1
            assert not snapshot["wardrobe"]["layers"]["legwear"]
            assert len(llm.calls) == 2
            assert [call["returned_tool"] for call in llm.calls] == [
                "reply_publish", "world_project",
            ]
            reply_schema = llm.calls[0]["tools"][0]["function"]["parameters"]
            assert "image_intent" not in reply_schema["properties"]
            assert all(
                "image_request" not in {tool["function"]["name"] for tool in call["tools"]}
                for call in llm.calls[1:]
            )
            assert not any(chunk.type == "image" for chunk in sender.chunks)
            assert any(chunk.type == "reply" for chunk in sender.chunks)

            turn_error_sender = CapturingSender()
            turn_error_runtime = AgentRuntime(FakeLLM([]), FakeComfy(), turn_error_sender)
            await turn_error_runtime._send_turn_error(
                "turn_error_probe",
                CHARACTER,
                "模型回复格式异常，请重新发送。",
            )
            assert any(chunk.type == "done" for chunk in turn_error_sender.chunks)
            assert not any(chunk.type == "image_status" for chunk in turn_error_sender.chunks)
            print("image_generation_toggle_probe: OK")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
