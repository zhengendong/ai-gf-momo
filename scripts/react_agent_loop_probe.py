"""Probe the replacement for the retired ReAct loop: one immutable Momo response."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.momo import MomoAgent
from backend.config import settings
from scripts.runtime_conversation_probe import CHARACTER, FakeLLM, setup_temp_app


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_response_probe_") as tmp:
            setup_temp_app(Path(tmp))
            llm = FakeLLM([
                {"tool": "wrong_tool", "arguments": {}},
                {"tool": "turn_respond", "arguments": {
                    "action": "她把手中的书轻轻合上，侧过身面向你。",
                    "speech": "好，我认真听你说。",
                    "image_intent": False,
                    "soul_candidate": None,
                    "persist_context": True,
                }},
            ])
            result = await MomoAgent(llm).respond(
                character=CHARACTER,
                prompt="测试上下文",
                interaction_mode="chat",
                image_generation_enabled=False,
            )
            assert result.output.speech == "好，我认真听你说。"
            assert len(llm.calls) == 2
            schema = llm.calls[-1]["tools"][0]["function"]["parameters"]
            assert schema["properties"]["image_intent"]["enum"] == [False]
            assert result.context_usage["estimated"] is True
            print("staged response probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
