"""Offline architecture assertions for the thin reply-first capability runtime."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.momo import MomoAgent
from backend.core.chat_history import chat_display_message
from backend.core.capability_runtime import POST_COMMIT_CAPABILITY_MANIFESTS
from backend.services.prompt_builder import _compact_phrase
from backend.tools.agent_tools import (
    momo_reply_tool_schemas,
    image_direction_tool_schema,
    world_projection_tool_schema,
)
from scripts.runtime_conversation_probe import native_tool_message


def main():
    assert not (ROOT / "backend" / "core" / "agent_loop.py").exists()
    assert not (ROOT / "backend" / "core" / "memory_proposals.py").exists()
    assert (ROOT / "backend" / "agents" / "world_projector.py").exists()
    assert (ROOT / "backend" / "agents" / "image_director.py").exists()
    assert set(POST_COMMIT_CAPABILITY_MANIFESTS) == {"image", "soul", "memory"}
    assert all(
        manifest.phase == "post_commit_async" and not manifest.blocking
        for manifest in POST_COMMIT_CAPABILITY_MANIFESTS.values()
    )

    reply_tools = momo_reply_tool_schemas(interaction_mode="chat")
    assert [item["function"]["name"] for item in reply_tools] == ["reply_publish"]
    response_schema = reply_tools[0]["function"]["parameters"]
    assert set(response_schema["required"]) == {
        "reply", "soul_candidate",
    }
    assert "maxLength" not in response_schema["properties"]["reply"]
    assert "image_intent" not in response_schema["properties"]
    image_reply = momo_reply_tool_schemas(interaction_mode="chat", image_enabled=True)[0]
    image_schema = image_reply["function"]["parameters"]
    assert "image_intent" in image_schema["properties"]
    assert "image_intent" in image_schema["required"]

    projection = world_projection_tool_schema(initializing=False)["function"]["parameters"]
    assert set(projection["required"]) == {"expected_version", "wardrobe", "scene"}
    assert projection["additionalProperties"] is False
    environment_schema = projection["properties"]["scene"]["properties"]["visual_environment"]
    assert "English visual phrase" in environment_schema["description"]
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
        "reply": "她安静地坐在你身边。" + "\n\n" + long_speech,
        "soul_candidate": None,
    }})
    output = MomoAgent._parse_response(
        message, interaction_mode="chat",
    )
    assert output.reply == "她安静地坐在你身边。\n\n" + long_speech
    legacy = {
        "id": "legacy", "turn_id": "turn-1", "type": "reply",
        "action": "[动作] 她合上书。 [台词] 我在听。",
        "speech": "我在听。",
    }
    assert chat_display_message(legacy) == {
        "id": "legacy", "turn_id": "turn-1", "type": "reply",
        "content": "她合上书。\n\n我在听。",
    }
    assert "action" in legacy
    conservative_scene_image = native_tool_message({"tool": "reply_publish", "arguments": {
        "reply": "她站在新场景中。" + "\n\n" + "我们到了。",
        "image_intent": False,
        "soul_candidate": None,
    }})
    scene_output = MomoAgent._parse_response(
        conservative_scene_image,
        interaction_mode="scene_transition",
        image_enabled=True,
    )
    assert scene_output.image_intent is False
    assert _compact_phrase('"maid cafe, warm light"', 18) == "maid cafe, warm light"

    agent_prompt = (ROOT / "config" / "agent.md").read_text(encoding="utf-8")
    director_prompt = (ROOT / "config" / "image_prompting_agent.md").read_text(encoding="utf-8")
    assert "`reply`" in agent_prompt and "reply_publish" in agent_prompt
    assert "image_intent" in agent_prompt
    assert "World" in agent_prompt
    for soul_guardrail in (
        "明确证明",
        "稳定感情",
        "实质变化",
        "普通情绪、调情、争执、一次性请求",
    ):
        assert soul_guardrail in agent_prompt
    assert "角色已经答应" in agent_prompt
    assert "新的可视变化" in agent_prompt
    assert "新的亲密或色情可视发展" in agent_prompt
    assert "拒绝" in agent_prompt
    assert "口交、足交、性交" in agent_prompt
    assert "只要回复正文写明已发生新的色情动作" in agent_prompt
    assert "不负责决定是否生图或改写剧情" in director_prompt
    assert "protected_visual_anchor" in director_prompt
    assert "recent_dialogue" in director_prompt
    assert "最近 5 轮已完成对话" in director_prompt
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
    assert "以回复正文叙述的已完成客观事实为准" in world_prompt
    assert "只使用简洁英文可视短语" in world_prompt
    establishment_prompt = (ROOT / "config" / "world_establisher.md").read_text(encoding="utf-8")
    assert "只使用简洁英文可视短语" in establishment_prompt

    print("architecture smoke: ok")


if __name__ == "__main__":
    main()
