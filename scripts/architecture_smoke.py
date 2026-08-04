"""Offline architecture assertions for the single Momo + World + Skill runtime."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.momo import MomoAgent, MomoOutputError
from backend.config import settings
from backend.core.image_job import build_image_job
from backend.core.state import capture_state_snapshot
from backend.core.world import apply_world_operations, inspect_world
from backend.services.prompt_builder import build_image_prompt
from backend.tools.agent_tools import agent_tool_schemas
from scripts.runtime_conversation_probe import CHARACTER, native_tool_message, setup_temp_app


def main():
    # The retired second semantic center must not remain in the repository.
    retired_paths = (
        "backend/agents/image.py",
        "backend/agents/image_director.py",
        "backend/core/business_knowledge.py",
        "backend/core/orchestrator.py",
        "backend/core/outfit_state.py",
        "backend/core/output_monitor.py",
        "config/image_director.md",
        "config/knowledge/router.json",
        "scripts/diagnose_runtime.py",
    )
    for relative_path in retired_paths:
        assert not (ROOT / relative_path).exists(), relative_path

    image_api = (ROOT / "backend" / "api" / "image.py").read_text(encoding="utf-8")
    comfyui = (ROOT / "backend" / "services" / "comfyui.py").read_text(encoding="utf-8")
    assert '@router.post("/generate"' not in image_api
    assert "load_character_profile" not in comfyui
    assert "build_workflow_from_template" not in comfyui

    parser = MomoAgent(None)
    step = parser._parse_native_step(native_tool_message({
        "tool": "world.inspect",
        "arguments": {},
    }))
    assert step.tool_call.tool == "world.inspect"
    try:
        parser._parse_native_step({"content": '{"reply":"旧回复协议"}'})
        raise AssertionError("legacy reply JSON must not enter the ReAct runtime")
    except MomoOutputError:
        pass
    base_tools = {item["function"]["name"] for item in agent_tool_schemas(interaction_mode="chat")}
    transition_tools = {
        item["function"]["name"]
        for item in agent_tool_schemas(interaction_mode="scene_transition")
    }
    image_tools = {
        item["function"]["name"]
        for item in agent_tool_schemas({"image_generation"}, interaction_mode="chat")
    }
    initializing_tools = {
        item["function"]["name"]
        for item in agent_tool_schemas(initializing=True)
    }
    assert "world_apply" not in base_tools
    assert {"wardrobe_remove", "wardrobe_wear", "wardrobe_replace"}.issubset(base_tools)
    assert "scene_set" in base_tools
    assert "scene_set" in transition_tools
    assert initializing_tools == {"world_inspect", "world_initialize"}
    assert "image_create" not in base_tools
    assert {"image_create", "image_cancel"}.issubset(image_tools)
    initialize_schema = next(
        item["function"]["parameters"]
        for item in agent_tool_schemas(initializing=True)
        if item["function"]["name"] == "world_initialize"
    )
    assert initialize_schema["additionalProperties"] is False
    wardrobe_schema = initialize_schema["properties"]["wardrobe"]
    assert wardrobe_schema["additionalProperties"] is False
    assert set(wardrobe_schema["required"]) == {
        "upper", "lower", "legwear", "footwear", "accessories",
    }
    scene_schema = initialize_schema["properties"]["scene"]
    assert set(scene_schema["required"]) == {
        "story_time", "location", "visual_environment",
    }
    assert "普通聊天从当前 World 连续推进" in next(
        item["function"]["description"]
        for item in agent_tool_schemas(interaction_mode="chat")
        if item["function"]["name"] == "turn_finalize"
    )
    finalize_schema = next(
        item["function"]["parameters"]
        for item in agent_tool_schemas(interaction_mode="chat")
        if item["function"]["name"] == "turn_finalize"
    )
    assert set(finalize_schema["properties"]) == {
        "reply",
        "soul_candidate",
        "persist_context",
        "observed_world_version",
        "grounded_receipts",
    }
    assert set(finalize_schema["required"]) == set(finalize_schema["properties"])
    momo_source = (ROOT / "backend" / "agents" / "momo.py").read_text(encoding="utf-8")
    loop_source = (ROOT / "backend" / "core" / "agent_loop.py").read_text(encoding="utf-8")
    agent_prompt = (ROOT / "config" / "agent.md").read_text(encoding="utf-8")
    assert "_tool_actions_in" not in momo_source
    assert "_build_step_prompt" not in loop_source
    assert "明确要求看角色" in agent_prompt
    assert "服饰或场景已经发生变化" in agent_prompt
    assert "亲密或色情剧情" in agent_prompt
    assert "不能只在 `reply` 中描写角色展示" in agent_prompt
    assert "不是固定词语匹配" in agent_prompt
    assert "Soul 与本轮立场" in agent_prompt
    assert "用户的请求是提议" in agent_prompt
    assert "对用户请求的总体倾向" in agent_prompt
    assert "不是具体情况清单" in agent_prompt
    memory_source = (ROOT / "backend" / "agents" / "memory.py").read_text(encoding="utf-8")
    long_term_source = (
        ROOT / "backend" / "core" / "long_term_memory.py"
    ).read_text(encoding="utf-8")
    soul_source = (ROOT / "backend" / "agents" / "soul.py").read_text(encoding="utf-8")
    assert '"op": "merge"' in memory_source
    assert '"op": "archive"' in memory_source
    assert "stale_long_term" in long_term_source
    assert "long_term_archive.jsonl" in long_term_source
    assert "SoulAgent" in soul_source
    assert '"changes": {' in soul_source
    assert '"emotional_tendency": "新的对用户情感总结"' in soul_source
    assert "changes 只写结论确实发生变化的字段" in soul_source
    assert 'soul_path = memory_dir / "soul.md"' not in memory_source

    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_architecture_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)

            opening = inspect_world(CHARACTER)
            assert opening["version"] == 0 and opening["initialized"] is True
            receipt = apply_world_operations(
                CHARACTER,
                [{"op": "wardrobe.remove", "item_id": "footwear_1"}],
                expected_version=0,
            )
            assert receipt.success and receipt.new_version == 1

            snapshot = capture_state_snapshot(CHARACTER)
            assert snapshot["scene"]["location"] == "bedroom"
            assert snapshot["scene"]["story_time"] == "evening"
            shot = {
                "camera": {"view": "foot_focus", "angle": "front_view", "pov": True},
                "action": {
                    "tags": ["sitting_on_bed", "presenting_feet"],
                    "text": "extending both feet toward the viewer",
                },
                "environment": "bedroom, warm light",
            }
            job = build_image_job(
                CHARACTER,
                "她脱下鞋后坐在床沿。",
                render_intent="脱鞋后展示双脚",
                shot=shot,
                state_snapshot=snapshot,
            )
            prompt = build_image_prompt(
                CHARACTER,
                reply=job.reply,
                state_snapshot=job.state_snapshot,
                shot=job.shot,
            )
            assert "black mary jane shoes" not in prompt
            assert "white thighhighs" in prompt
            assert "bedroom" in prompt and "foot_focus" in prompt
            semantic_only = dict(snapshot)
            semantic_only["scene"] = {
                "story_time": "after school",
                "location": "senior's home",
                "visual_environment": ["cozy home entryway", "warm indoor lighting"],
            }
            semantic_prompt = build_image_prompt(
                CHARACTER,
                state_snapshot=semantic_only,
                shot={
                    "camera": {"view": "full_shot", "pov": False},
                    "action": {"tags": ["standing"], "text": None},
                    "environment": "wooden floor",
                },
            )
            assert "senior's home" not in semantic_prompt
            assert "after school" not in semantic_prompt
            assert "cozy home entryway" in semantic_prompt
            assert job.render_intent == "脱鞋后展示双脚"

            skill = (root / "config" / "skills" / "image_generation" / "SKILL.md")
            assert skill.exists() and "image_create" in skill.read_text(encoding="utf-8")
    finally:
        settings.base_dir = original_base

    print("architecture smoke: ok")


if __name__ == "__main__":
    main()
