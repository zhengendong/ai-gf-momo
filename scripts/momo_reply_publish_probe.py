"""Probe immutable Momo reply publication and one native format repair."""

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
                {"tool": "reply_publish", "arguments": {
                    "reply": "她把手中的书轻轻合上，侧过身面向你。" + "\n\n" + "好，我认真听你说。",
                    "soul_candidate": None,
                }},
            ])
            result = await MomoAgent(llm).respond(
                character=CHARACTER,
                prompt="测试上下文",
                interaction_mode="chat",
            )
            assert result.output.reply == "她把手中的书轻轻合上，侧过身面向你。\n\n好，我认真听你说。"
            assert len(llm.calls) == 2
            schema = llm.calls[-1]["tools"][0]["function"]["parameters"]
            assert "image_intent" not in schema["properties"]
            assert "maxLength" not in schema["properties"]["reply"]
            assert result.context_usage["estimated"] is True

            long_action = "她从厨房走到餐桌前，把准备好的餐点逐一摆好，又转身取来温热的饮品。" * 8
            long_result = await MomoAgent(FakeLLM([
                {"tool": "reply_publish", "arguments": {
                    "reply": long_action + "\n\n" + "都准备好了，你尝尝看。",
                    "soul_candidate": None,
                }},
            ])).respond(
                character=CHARACTER,
                prompt="测试长动作段",
                interaction_mode="chat",
            )
            assert long_result.output.reply == long_action + "\n\n都准备好了，你尝尝看。"

            multiline_action = "她抬起手臂。\n\n她把准备好的餐点放到桌上。"
            multiline_speech = "已经做好了。\n\n你尝尝看。"
            multiline_llm = FakeLLM([
                {"tool": "reply_publish", "arguments": {
                    "reply": multiline_action + "\n\n" + multiline_speech,
                    "soul_candidate": None,
                }},
            ])
            multiline_result = await MomoAgent(multiline_llm).respond(
                character=CHARACTER,
                prompt="测试多段空白规范化",
                interaction_mode="chat",
            )
            assert multiline_result.output.reply == multiline_action + "\n\n" + multiline_speech
            assert len(multiline_llm.calls) == 1
            print("reply publication probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
