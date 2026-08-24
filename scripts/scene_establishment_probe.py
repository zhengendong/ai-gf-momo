"""Verify opening/transition World establishment precedes Momo narration."""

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
from backend.core.state import read_state_snapshot, write_uninitialized_state
from scripts.runtime_conversation_probe import (
    CHARACTER, CapturingSender, FakeComfy, FakeLLM, setup_temp_app,
)


def complete_wardrobe() -> dict:
    return {
        "upper": [{"id": "dress", "category": "outerwear", "tag": "blue_cafe_uniform"}],
        "lower": [{"id": "dress", "category": "outerwear", "tag": "blue_cafe_uniform"}],
        "legwear": [],
        "footwear": [],
        "accessories": [],
    }


def world_call(*, expected_version: int, initializing: bool, location: str) -> dict:
    return {"tool": "world_project", "arguments": {
        "expected_version": expected_version,
        "wardrobe": complete_wardrobe() if initializing else None,
        "scene": {
            "story_time": "Saturday afternoon",
            "location": location,
            "visual_environment": [location, "warm sunlight"],
        },
    }}


def reply_call(action: str) -> dict:
    return {"tool": "reply_publish", "arguments": {
        "action": action,
        "speech": "你来了，坐这里吧。",
        "soul_candidate": None,
        "persist_context": True,
    }}


def image_calls(*, state_version: int, reason: str) -> list[dict]:
    return [
        {"tool": "skill_load", "arguments": {"name": "image_generation"}},
        {"tool": "image_request", "arguments": {
            "state_version": state_version,
            "reason": reason,
        }},
        {"tool": "turn_complete", "arguments": {}},
        {"tool": "image_direct", "arguments": {
            "render_intent": reason,
            "camera": {"view": "medium_shot", "angle": None, "pov": True},
            "action": {"tags": ["looking_at_viewer"], "text": None},
            "environment": "warm sunlight",
        }},
    ]


async def flush_background():
    if bg_tasks.active_count:
        await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)


async def opening_success(root: Path):
    setup_temp_app(root)
    write_uninitialized_state(CHARACTER)
    llm = FakeLLM([
        world_call(expected_version=0, initializing=True, location="maid_cafe"),
        reply_call("她赤足站在女仆咖啡厅的窗边，朝你轻轻招手。"),
        *image_calls(state_version=1, reason="展示新建立的女仆咖啡厅开场画面"),
    ])
    sender = CapturingSender()
    runtime = AgentRuntime(llm, FakeComfy(), sender)
    await runtime.handle_initial_scene("opening", CHARACTER)
    await flush_background()

    assert [call["returned_tool"] for call in llm.calls] == [
        "world_project", "reply_publish", "skill_load", "image_request",
        "turn_complete", "image_direct",
    ]
    second_request = json.dumps(llm.calls[1]["messages"], ensure_ascii=False)
    assert "maid_cafe" in second_request
    types = [chunk.type for chunk in sender.chunks]
    assert types.index("state_update") < types.index("reply")
    assert read_state_snapshot(CHARACTER)["initialized"] is True


async def opening_failure_rolls_back(root: Path):
    setup_temp_app(root)
    write_uninitialized_state(CHARACTER)
    llm = FakeLLM([
        world_call(expected_version=0, initializing=True, location="maid_cafe"),
        {"tool": "wrong_tool", "arguments": {}},
        {"tool": "wrong_tool", "arguments": {}},
    ])
    sender = CapturingSender()
    runtime = AgentRuntime(llm, FakeComfy(), sender)
    await runtime.handle_initial_scene("opening_failure", CHARACTER)

    assert read_state_snapshot(CHARACTER)["initialized"] is False
    assert not any(chunk.type == "reply" for chunk in sender.chunks)


async def transition_success(root: Path):
    setup_temp_app(root)
    llm = FakeLLM([
        world_call(expected_version=0, initializing=False, location="riverside_park"),
        reply_call("她已经站在河畔公园的树荫下，回头望向你。"),
        *image_calls(state_version=1, reason="展示角色抵达河畔公园后的新画面"),
    ])
    sender = CapturingSender()
    runtime = AgentRuntime(llm, FakeComfy(), sender)
    await runtime.handle_scene_transition("transition", CHARACTER, mode="auto")
    await flush_background()

    assert [call["returned_tool"] for call in llm.calls] == [
        "world_project", "reply_publish", "skill_load", "image_request",
        "turn_complete", "image_direct",
    ]
    snapshot = read_state_snapshot(CHARACTER)
    assert snapshot["scene"]["location"] == "riverside_park"
    types = [chunk.type for chunk in sender.chunks]
    assert types.index("state_update") < types.index("reply")


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_opening_world_first_") as tmp:
            await opening_success(Path(tmp))
        with tempfile.TemporaryDirectory(prefix="ai_gf_opening_rollback_") as tmp:
            await opening_failure_rolls_back(Path(tmp))
        with tempfile.TemporaryDirectory(prefix="ai_gf_transition_world_first_") as tmp:
            await transition_success(Path(tmp))
        print("scene establishment probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
