"""Offline architecture assertions for the thin reply-first capability runtime."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.momo import MomoAgent, MomoOutputError
from backend.services.prompt_builder import _compact_phrase
from backend.tools.agent_tools import (
    agent_tool_schemas,
    image_direction_tool_schema,
    world_projection_tool_schema,
)
from scripts.runtime_conversation_probe import native_tool_message


def main():
    assert not (ROOT / "backend" / "core" / "agent_loop.py").exists()
    assert not (ROOT / "backend" / "core" / "memory_proposals.py").exists()
    assert (ROOT / "backend" / "agents" / "world_projector.py").exists()
    assert (ROOT / "backend" / "agents" / "image_director.py").exists()

    reply_tools = agent_tool_schemas(interaction_mode="chat")
    assert [item["function"]["name"] for item in reply_tools] == ["reply_publish"]
    response_schema = reply_tools[0]["function"]["parameters"]
    assert set(response_schema["required"]) == {
        "action", "speech", "soul_candidate", "persist_context",
    }
    assert response_schema["properties"]["action"]["maxLength"] == 160
    assert "maxLength" not in response_schema["properties"]["speech"]
    assert "image_intent" not in response_schema["properties"]
    image_reply = agent_tool_schemas(interaction_mode="chat", image_enabled=True)[0]
    image_schema = image_reply["function"]["parameters"]
    assert "image_intent" in image_schema["properties"]
    assert "image_intent" in image_schema["required"]

    projection = world_projection_tool_schema(initializing=False)["function"]["parameters"]
    assert set(projection["required"]) == {"expected_version", "wardrobe", "scene"}
    assert projection["additionalProperties"] is False
    initial_projection = world_projection_tool_schema(initializing=True)["function"]["parameters"]
    assert set(initial_projection["properties"]["wardrobe"]["required"]) == {
        "upper", "lower", "legwear", "footwear", "accessories",
    }
    direction_tool = image_direction_tool_schema()["function"]
    assert direction_tool["name"] == "image_direct"
    assert set(direction_tool["parameters"]["required"]) == {
        "render_intent", "camera", "action",
    }
    assert "environment" not in direction_tool["parameters"]["properties"]

    long_speech = "我在听。" * 60
    message = native_tool_message({"tool": "reply_publish", "arguments": {
        "action": "她安静地坐在你身边。",
        "speech": long_speech,
        "soul_candidate": None,
        "persist_context": True,
    }})
    output = MomoAgent._parse_response(
        message, interaction_mode="chat",
    )
    assert output.action == "她安静地坐在你身边。"
    assert output.speech == long_speech
    assert output.reply_text.startswith("[动作]")
    try:
        bad = native_tool_message({"tool": "reply_publish", "arguments": {
            "action": "第一段\n第二段", "speech": "台词",
            "soul_candidate": None, "persist_context": True,
        }})
        MomoAgent._parse_response(bad, interaction_mode="chat")
        raise AssertionError("multi-paragraph action must fail")
    except MomoOutputError:
        pass
    try:
        missing_scene_image = native_tool_message({"tool": "reply_publish", "arguments": {
            "action": "她站在新场景中。",
            "speech": "我们到了。",
            "image_intent": {"requested": False, "reason": "跳过"},
            "soul_candidate": None,
            "persist_context": True,
        }})
        MomoAgent._parse_response(
            missing_scene_image,
            interaction_mode="scene_transition",
            image_enabled=True,
        )
        raise AssertionError("scene transition must request an image when enabled")
    except MomoOutputError:
        pass
    assert _compact_phrase('"maid cafe, warm light"', 18) == "maid cafe, warm light"

    agent_prompt = (ROOT / "config" / "agent.md").read_text(encoding="utf-8")
    director_prompt = (ROOT / "config" / "image_prompting_agent.md").read_text(encoding="utf-8")
    assert "action" in agent_prompt and "speech" in agent_prompt and "reply_publish" in agent_prompt
    assert "image_intent" in agent_prompt
    assert "World" in agent_prompt
    for soul_guardrail in (
        "明确且稳定的变化证据",
        "不总结整份 Soul",
        "普通开心、生气、调情、分歧、单次请求",
        "与当前 Soul 大差不差",
        "后台 SoulAgent 独立审核",
    ):
        assert soul_guardrail in agent_prompt
    assert "角色已经答应" in agent_prompt
    assert "有意义的可视变化" in agent_prompt
    assert "亲密、色情剧情" in agent_prompt
    assert "拒绝" in agent_prompt
    assert "不负责决定是否生图或改写剧情" in director_prompt
    assert "protected_visual_anchor" in director_prompt
    assert "完成瞬间" in director_prompt and "最终状态" in director_prompt
    assert "你的业务职责" in director_prompt
    assert "如何导演这一帧" in director_prompt
    assert "镜头词示例" in director_prompt
    assert "姿势与动作写法" in director_prompt
    assert "fellatio" in director_prompt
    assert "footjob" in director_prompt
    assert "doggystyle" in director_prompt
    assert "internal_cumshot" in director_prompt
    world_prompt = (ROOT / "config" / "world_projector.md").read_text(encoding="utf-8")
    assert "fixed_reply" in world_prompt and "current_world" in world_prompt
    assert "speech 不能" in world_prompt

    print("architecture smoke: ok")


if __name__ == "__main__":
    main()
