"""Offline probe for immutable reply followed by repairable World projection."""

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
from backend.core.runtime import AgentRuntime
from backend.core.state import read_state_snapshot
from scripts.runtime_conversation_probe import (
    CHARACTER, CapturingSender, FakeComfy, FakeLLM, setup_temp_app,
)


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_staged_turn_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            config_path = root / "config" / "settings.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["image_generation"] = {"enabled": False}
            config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

            before = read_state_snapshot(CHARACTER)
            llm = FakeLLM([
                {"tool": "turn_respond", "arguments": {
                    "action": "她仍坐在床边，指尖轻轻理了理裙摆。",
                    "speech": "我在听，你继续说。",
                    "image_intent": False,
                    "soul_candidate": None,
                    "persist_context": True,
                }},
                # First projection is invalid and must be repaired without
                # regenerating or changing the already delivered reply.
                {"tool": "world_project", "arguments": {
                    "expected_version": 99, "wardrobe": None, "scene": None,
                }},
                {"tool": "world_project", "arguments": {
                    "expected_version": 0, "wardrobe": None, "scene": None,
                }},
            ])
            sender = CapturingSender()
            runtime = AgentRuntime(llm, FakeComfy(), sender)
            await runtime.handle_message("staged_turn", CHARACTER, "我想继续聊聊")

            assert read_state_snapshot(CHARACTER) == before
            assert [call["tools"][0]["function"]["name"] for call in llm.calls] == [
                "turn_respond", "world_project", "world_project",
            ]
            replies = [chunk for chunk in sender.chunks if chunk.type == "reply"]
            assert len(replies) == 1
            assert "我在听，你继续说" in replies[0].content
            assert not any(chunk.type == "image" for chunk in sender.chunks)
            print("turn transaction probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
