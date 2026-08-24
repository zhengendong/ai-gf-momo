"""Offline architecture assertions for the staged reply-first runtime."""

from __future__ import annotations

import tempfile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.momo import MomoAgent, MomoOutputError
from backend.config import settings
from backend.tools.agent_tools import (
    agent_tool_schemas,
    image_direction_tool_schema,
    world_projection_tool_schema,
)
from scripts.runtime_conversation_probe import CHARACTER, native_tool_message, setup_temp_app


def main():
    assert not (ROOT / "backend" / "core" / "agent_loop.py").exists()
    assert (ROOT / "backend" / "agents" / "world_projector.py").exists()
    assert (ROOT / "backend" / "agents" / "image_director.py").exists()

    enabled = agent_tool_schemas(interaction_mode="chat", image_generation_enabled=True)
    disabled = agent_tool_schemas(interaction_mode="chat", image_generation_enabled=False)
    assert [item["function"]["name"] for item in enabled] == ["turn_respond"]
    assert [item["function"]["name"] for item in disabled] == ["turn_respond"]
    response_schema = enabled[0]["function"]["parameters"]
    assert set(response_schema["required"]) == {
        "action", "speech", "image_intent", "soul_candidate", "persist_context",
    }
    assert response_schema["properties"]["action"]["maxLength"] == 160
    assert response_schema["properties"]["speech"]["maxLength"] == 180
    assert disabled[0]["function"]["parameters"]["properties"]["image_intent"]["enum"] == [False]

    projection = world_projection_tool_schema(initializing=False)["function"]["parameters"]
    assert set(projection["required"]) == {"expected_version", "wardrobe", "scene"}
    assert projection["additionalProperties"] is False
    initial_projection = world_projection_tool_schema(initializing=True)["function"]["parameters"]
    assert set(initial_projection["properties"]["wardrobe"]["required"]) == {
        "upper", "lower", "legwear", "footwear", "accessories",
    }
    assert image_direction_tool_schema()["function"]["name"] == "image_direct"

    message = native_tool_message({"tool": "turn_respond", "arguments": {
        "action": "她安静地坐在你身边。",
        "speech": "我在听。",
        "image_intent": False,
        "soul_candidate": None,
        "persist_context": True,
    }})
    output = MomoAgent._parse_response(
        message, interaction_mode="chat", image_generation_enabled=True,
    )
    assert output.action == "她安静地坐在你身边。"
    assert output.speech == "我在听。"
    assert output.reply_text.startswith("[动作]")
    try:
        bad = native_tool_message({"tool": "turn_respond", "arguments": {
            "action": "第一段\n第二段", "speech": "台词", "image_intent": False,
            "soul_candidate": None, "persist_context": True,
        }})
        MomoAgent._parse_response(bad, interaction_mode="chat", image_generation_enabled=True)
        raise AssertionError("multi-paragraph action must fail")
    except MomoOutputError:
        pass

    agent_prompt = (ROOT / "config" / "agent.md").read_text(encoding="utf-8")
    projector_prompt = (ROOT / "config" / "world_projector.md").read_text(encoding="utf-8")
    director_prompt = (ROOT / "config" / "image_prompting_agent.md").read_text(encoding="utf-8")
    assert "action" in agent_prompt and "speech" in agent_prompt and "image_intent" in agent_prompt
    assert "不直接输出 World 操作" in agent_prompt
    assert "不是角色 Agent" in projector_prompt
    assert "不能改变回复" in director_prompt

    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_architecture_") as tmp:
            setup_temp_app(Path(tmp))
            assert settings.get_character_dir(CHARACTER).exists()
    finally:
        settings.base_dir = original_base

    print("architecture smoke: ok")


if __name__ == "__main__":
    main()
