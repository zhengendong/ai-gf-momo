"""Offline turn probe for Momo-controlled World and frozen image transactions."""

from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.core.background_tasks import bg_tasks
from backend.core.runtime import AgentRuntime
from backend.core.state import read_state_snapshot, read_status
from scripts.runtime_conversation_probe import (
    CHARACTER,
    CapturingSender,
    FakeComfy,
    FakeLLM,
    setup_temp_app,
)


def _finalize_after_image(_system, user, _fake):
    world_receipt = re.findall(r'"receipt_id": "(world_[a-f0-9]+)"', user)[-1]
    return {
        "tool": "turn.finalize",
        "arguments": {
            "reply": "她把鞋脱到一旁，坐在床沿向你伸出双脚。",
            "soul_candidate": None,
            "persist_context": True,
            "observed_world_version": 1,
            "grounded_receipts": [world_receipt],
        },
    }


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_turn_react_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            llm = FakeLLM([
                {"tool": "wardrobe.remove", "arguments": {
                    "expected_version": 0,
                    "item_id": "footwear_1",
                }},
                {"tool": "skill.load", "arguments": {"name": "image_generation"}},
                {"tool": "image.create", "arguments": {
                    "state_version": 1,
                    "render_intent": "脱鞋后坐在床沿向玩家展示双脚",
                    "camera": {"view": "foot_focus", "angle": "front_view", "pov": True},
                    "action": {
                        "tags": ["sitting_on_bed", "presenting_feet", "looking_at_viewer"],
                        "text": "extending both feet toward the viewer after removing her shoes",
                    },
                    "environment": "bedroom, warm light, bed edge and floor below",
                }},
                _finalize_after_image,
            ])
            sender = CapturingSender()
            runtime = AgentRuntime(llm, FakeComfy(), sender)
            await runtime.handle_message("react_turn", CHARACTER, "把鞋脱了，坐到床边给我看看")
            if bg_tasks.active_count:
                await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)

            snapshot = read_state_snapshot(CHARACTER)
            assert not snapshot["wardrobe"]["layers"]["footwear"]
            assert snapshot["wardrobe"]["layers"]["legwear"]
            assert "black mary jane shoes" not in read_status(CHARACTER)
            assert len(llm.calls) == 4
            assert "Image Generation Skill" in llm.calls[2]["user"]
            assert any(chunk.type == "image" for chunk in sender.chunks)

            history = json.loads(
                (root / "characters" / CHARACTER / "images" / "_history.json").read_text(encoding="utf-8")
            )
            prompt = history[-1]["prompt"]
            generation = history[-1]["generation"]
            assert generation["state_version"] == 1
            assert generation["render_intent"].startswith("脱鞋后")
            assert "black mary jane shoes" not in prompt
            assert "white thighhighs" in prompt
            assert "barefoot" not in prompt
            assert "extending both feet toward the viewer" in prompt

            # A failed World action is an Observation, not a false completed
            # action.  The same Agent can recover and finalize a refusal.
            failure_llm = FakeLLM([
                {"tool": "wardrobe.remove", "arguments": {
                    "expected_version": 1,
                    "item_id": "missing_shoes",
                }},
                lambda _system, user, _fake: {
                    "tool": "turn.finalize",
                    "arguments": {
                        "reply": "鞋子已经不在脚上了，没有东西可以再脱。",
                        "soul_candidate": None,
                        "persist_context": True,
                        "observed_world_version": 1,
                        "grounded_receipts": [],
                    },
                } if '"success": false' in user else (_ for _ in ()).throw(AssertionError("missing failure observation")),
            ])
            failure_sender = CapturingSender()
            failure_runtime = AgentRuntime(failure_llm, FakeComfy(), failure_sender)
            before_failure = read_state_snapshot(CHARACTER)
            await failure_runtime.handle_message("failure_turn", CHARACTER, "再把鞋脱掉")
            assert read_state_snapshot(CHARACTER) == before_failure
            assert any(chunk.type == "text" for chunk in failure_sender.chunks)
            assert not any(chunk.type == "image" for chunk in failure_sender.chunks)

            # A scene update in ordinary chat is transactional too. If the
            # Agent never safely finalizes, the committed scene is restored.
            before_scene_failure = read_state_snapshot(CHARACTER)
            scene_failure_llm = FakeLLM([
                {"tool": "scene.set", "arguments": {
                    "expected_version": 1,
                    "scene": {
                        "story_time": "night",
                        "location": "riverside",
                        "visual_environment": ["quiet riverside", "city lights"],
                    },
                }},
                *[
                    {"tool": "world.inspect", "arguments": {}}
                    for _ in range(7)
                ],
            ])
            scene_failure_sender = CapturingSender()
            scene_failure_runtime = AgentRuntime(
                scene_failure_llm,
                FakeComfy(),
                scene_failure_sender,
            )
            await scene_failure_runtime.handle_message(
                "scene_failure_turn",
                CHARACTER,
                "我们已经走到河边了",
            )
            assert read_state_snapshot(CHARACTER) == before_scene_failure
            assert not any(chunk.type == "image" for chunk in scene_failure_sender.chunks)
            print("turn transaction probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
