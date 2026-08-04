"""Exercise one Momo-controlled World and Image Skill tool loop."""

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

from backend.agents.momo import MomoAgent
from backend.config import settings
from backend.core.agent_loop import AgentLoopError
from backend.core.background_tasks import bg_tasks
from backend.core.runtime import AgentRuntime
from backend.core.state import read_state_snapshot, read_status
from scripts.runtime_conversation_probe import (
    CHARACTER,
    CapturingSender,
    FakeComfy,
    FakeLLM,
    native_tool_message,
    setup_temp_app,
)


class ReactiveFakeLLM:
    def __init__(self):
        self.calls: list[dict] = []

    async def tool_call(self, *, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        self.calls.append({"messages": json.loads(json.dumps(messages)), "tools": tools, "kwargs": kwargs})
        index = len(self.calls)
        if index == 1:
            assert not any(tool["function"]["name"] == "image_create" for tool in tools)
            message = native_tool_message({
                "tool": "wardrobe.remove",
                "arguments": {
                    "expected_version": 0,
                    "item_id": "footwear_1",
                },
            })
            message["reasoning_content"] = "provider reasoning must survive the next tool step"
            return message
        if index == 2:
            assert messages[-1]["role"] == "tool"
            assert messages[-2]["reasoning_content"].startswith("provider reasoning")
            assert '"success": true' in messages[-1]["content"]
            assert not any(tool["function"]["name"] == "image_create" for tool in tools)
            return native_tool_message({
                "tool": "skill.load",
                "arguments": {"name": "image_generation"},
            })
        if index == 3:
            assert messages[-1]["role"] == "tool"
            assert "Image Generation Skill" in messages[-1]["content"]
            assert any(tool["function"]["name"] == "image_create" for tool in tools)
            return native_tool_message({
                "tool": "image.create",
                "arguments": {
                    "state_version": 1,
                    "render_intent": "脱鞋后坐在床边向玩家展示双脚",
                    "camera": {"view": "foot_focus", "angle": "front_view", "pov": True},
                    "action": {
                        "tags": ["sitting_on_bed", "presenting_feet", "shy"],
                        "text": "extending both feet toward the viewer from the bed edge",
                    },
                    "environment": "bedroom, warm light",
                },
            })
        if index == 4:
            receipts = []
            for message in messages:
                if message.get("role") == "tool":
                    receipts.extend(re.findall(r'"receipt_id": "(world_[a-f0-9]+)"', message["content"]))
            assert receipts
            return native_tool_message({
                "tool": "turn.finalize",
                "arguments": {
                    "reply": "她把鞋脱到床边，坐下来把双脚伸向你。\n\n“这样看得清楚吗？”",
                    "soul_candidate": None,
                    "persist_context": True,
                    "observed_world_version": 1,
                    "grounded_receipts": [receipts[-1]],
                },
            })
        raise RuntimeError("unexpected Agent step")


class RollbackFakeLLM:
    """Change World, then repeatedly fail finalize receipt grounding."""

    def __init__(self):
        self.calls = 0

    async def tool_call(self, *, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        self.calls += 1
        if self.calls == 1:
            return native_tool_message({
                "tool": "wardrobe.remove",
                "arguments": {
                    "expected_version": 1,
                    "item_id": "legwear_1",
                },
            })
        return native_tool_message({
            "tool": "turn.finalize",
            "arguments": {
                "reply": "这条回复没有引用状态回执，因此不能提交。",
                "soul_candidate": None,
                "persist_context": True,
                "observed_world_version": 2,
                "grounded_receipts": [],
            },
        })


class RepairRetryFakeLLM:
    """Return one malformed tool call, then one repaired native tool call."""

    def __init__(self):
        self.calls: list[dict] = []

    async def tool_call(self, *, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        self.calls.append({
            "messages": json.loads(json.dumps(messages)),
            "tools": json.loads(json.dumps(tools)),
            "kwargs": dict(kwargs),
        })
        if len(self.calls) == 1:
            message = native_tool_message({
                "tool": "turn.finalize",
                "arguments": {
                    "reply": "第一次故意返回坏 JSON。",
                    "soul_candidate": None,
                    "persist_context": True,
                    "observed_world_version": 0,
                    "grounded_receipts": [],
                },
            })
            message["tool_calls"][0]["function"]["arguments"] = (
                '{"reply":"第一次故意返回坏 JSON。","soul_candidate":null,'
                '"persist_context":true,"observed_world_version":0,'
                '"grounded_receipts":[}'
            )
            return message
        if len(self.calls) == 2:
            replay = self.calls[-1]["messages"]
            assert replay[-1]["role"] == "user"
            assert "协议修复" in replay[-1]["content"]
            assert not any(
                message.get("role") == "assistant" and message.get("tool_calls")
                for message in replay[1:]
            )
            return native_tool_message({
                "tool": "turn.finalize",
                "arguments": {
                    "reply": "第二次返回合法工具调用。",
                    "soul_candidate": None,
                    "persist_context": True,
                    "observed_world_version": 0,
                    "grounded_receipts": [],
                },
            })
        raise RuntimeError("unexpected repair retry count")


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_react_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            llm = ReactiveFakeLLM()
            sender = CapturingSender()
            runtime = AgentRuntime(llm, FakeComfy(), sender)
            await runtime.handle_message("react_session", CHARACTER, "把鞋脱了，坐到床边给我看看")
            if bg_tasks.active_count:
                await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)

            snapshot = read_state_snapshot(CHARACTER)
            assert snapshot["version"] == 1
            assert not snapshot["wardrobe"]["layers"]["footwear"]
            assert "black_mary_jane_shoes" not in read_status(CHARACTER)
            assert len(llm.calls) == 4
            assert any(chunk.type == "text" for chunk in sender.chunks)
            assert any(chunk.type == "image" for chunk in sender.chunks)
            history_path = root / "characters" / CHARACTER / "images" / "_history.json"
            history = json.loads(history_path.read_text(encoding="utf-8"))
            assert history[-1]["generation"]["render_intent"].startswith("脱鞋后")
            assert history[-1]["generation"]["state_version"] == 1

            before_failed_turn = read_state_snapshot(CHARACTER)
            before_failed_status = read_status(CHARACTER)
            rollback_llm = RollbackFakeLLM()
            rollback_sender = CapturingSender()
            rollback_runtime = AgentRuntime(rollback_llm, FakeComfy(), rollback_sender)
            rollback_runtime.agent_loop.max_steps = 3
            try:
                await rollback_runtime.agent_loop.run(
                    character=CHARACTER,
                    initial_prompt="脱掉袜子，但故意不要正确结束工具回合",
                )
                raise AssertionError("unfinalized Agent loop should fail")
            except AgentLoopError:
                pass
            after_failed_turn = read_state_snapshot(CHARACTER)
            assert rollback_llm.calls == 3
            assert after_failed_turn == before_failed_turn
            assert read_status(CHARACTER) == before_failed_status

            def finalize_after_cancel(_system, user, _fake):
                receipt = re.findall(r'"receipt_id": "(world_[a-f0-9]+)"', user)[-1]
                return {
                    "tool": "turn.finalize",
                    "arguments": {
                        "reply": "她取消了原来的镜头，脱下袜子后才重新看向你。",
                        "soul_candidate": None,
                        "persist_context": True,
                        "observed_world_version": 2,
                        "grounded_receipts": [receipt],
                    },
                }

            cancel_llm = FakeLLM([
                {"tool": "skill.load", "arguments": {"name": "image_generation"}},
                {"tool": "image.create", "arguments": {
                    "state_version": 1,
                    "render_intent": "原本准备展示双脚",
                    "camera": {"view": "foot_focus", "pov": True},
                    "action": {"tags": ["sitting"], "text": "sitting toward the viewer"},
                    "environment": "bedroom",
                }},
                {"tool": "image.cancel", "arguments": {}},
                {"tool": "wardrobe.remove", "arguments": {
                    "expected_version": 1,
                    "item_id": "legwear_1",
                }},
                {"tool": "image.create", "arguments": {
                    "state_version": 2,
                    "render_intent": "取消旧镜头并脱下袜子后的修正版画面",
                    "camera": {"view": "foot_focus", "pov": True},
                    "action": {"tags": ["sitting", "bare_feet"], "text": "showing bare feet after removing her socks"},
                    "environment": "bedroom",
                }},
                finalize_after_cancel,
            ])
            cancel_runtime = AgentRuntime(cancel_llm, FakeComfy(), CapturingSender())
            cancel_result = await cancel_runtime.agent_loop.run(
                character=CHARACTER,
                initial_prompt="先准备镜头，发现还要脱袜后取消并修正。",
            )
            assert cancel_result.image_job is not None
            assert read_state_snapshot(CHARACTER)["version"] == 2
            assert not read_state_snapshot(CHARACTER)["wardrobe"]["layers"]["legwear"]
            repair_llm = RepairRetryFakeLLM()
            repair_agent = MomoAgent(repair_llm)
            repair_turn = repair_agent.begin_turn(character=CHARACTER, prompt="只做一次协议修复重试测试")
            repair_step = await repair_agent.step(turn=repair_turn)
            assert repair_step.tool_call.tool == "turn.finalize"
            assert len(repair_llm.calls) == 2
            assert len(repair_turn.messages) == 4
            assert repair_turn.messages[-2]["role"] == "user"
            assert "协议修复" in repair_turn.messages[-2]["content"]
            assert repair_turn.messages[-1]["tool_calls"][0]["function"]["name"] == "turn_finalize"
            print("react agent loop probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
