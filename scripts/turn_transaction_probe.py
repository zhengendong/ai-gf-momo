"""Offline probe for immutable reply followed by repairable capabilities."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.core.background_tasks import bg_tasks
from backend.core.runtime import AgentRuntime
from backend.core.state import read_state_snapshot
from backend.core.turn_revisions import latest_turn_revision_state
from scripts.runtime_conversation_probe import (
    CHARACTER, CapturingSender, FakeComfy, FakeLLM, setup_temp_app,
)


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_capability_turn_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            config_path = root / "config" / "settings.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["image_generation"] = {"enabled": False}
            config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

            before = read_state_snapshot(CHARACTER)
            llm = FakeLLM([
                {"tool": "reply_publish", "arguments": {
                    "reply": "她仍坐在床边，指尖轻轻理了理裙摆。" + "\n\n" + "我在听，你继续说。",
                    "soul_candidate": None,
                }},
                # First World projection is invalid and must be repaired without
                # regenerating or changing the already delivered reply.
                {"tool": "world_project", "arguments": {
                    "expected_version": 99,
                    "wardrobe": {
                        "upper": [{"id": "top", "category": "outerwear", "tag": "white_shirt"}],
                        "lower": [{"id": "skirt", "category": "outerwear", "tag": "black_pleated_skirt"}],
                        "legwear": [], "footwear": [], "accessories": [],
                    },
                    "scene": None,
                }},
                {"tool": "world_project", "arguments": {
                    "expected_version": 0,
                    "wardrobe": None,
                    "scene": None,
                }},
            ])
            sender = CapturingSender()
            runtime = AgentRuntime(llm, FakeComfy(), sender)
            assert latest_turn_revision_state(CHARACTER) is None
            await runtime.handle_message("capability_turn", CHARACTER, "我想继续聊聊")

            assert read_state_snapshot(CHARACTER) == before
            assert [call["returned_tool"] for call in llm.calls] == [
                "reply_publish", "world_project", "world_project",
            ]
            replies = [chunk for chunk in sender.chunks if chunk.type == "reply"]
            assert len(replies) == 1
            assert "我在听，你继续说" in replies[0].content
            assert not any(chunk.type == "image" for chunk in sender.chunks)
            revision = latest_turn_revision_state(CHARACTER)
            assert revision is not None
            revision_chunks = [
                chunk for chunk in sender.chunks if chunk.type == "turn_revision_state"
            ]
            assert len(revision_chunks) == 1
            assert json.loads(revision_chunks[0].content) == revision
            await bg_tasks.wait_for_character(CHARACTER)
            print("turn transaction probe: ok")
    finally:
        await bg_tasks.wait_for_character(CHARACTER)
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
