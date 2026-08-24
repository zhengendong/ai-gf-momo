"""Offline architecture assertions for the reply-first capability runtime."""

from __future__ import annotations

import tempfile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.momo import MomoAgent, MomoOutputError
from backend.config import settings
from backend.core.memory_proposals import (
    mark_proposals_reviewed,
    pending_proposal_evidence,
    queue_memory_proposal,
)
from backend.tools.agent_tools import (
    agent_tool_schemas,
    image_direction_tool_schema,
    image_skip_tool_schema,
    image_request_tool_schema,
    memory_propose_tool_schema,
    skill_load_tool_schema,
    turn_complete_tool_schema,
    world_commit_tool_schema,
    world_no_change_tool_schema,
    world_projection_tool_schema,
)
from scripts.runtime_conversation_probe import CHARACTER, native_tool_message, setup_temp_app


def main():
    assert not (ROOT / "backend" / "core" / "agent_loop.py").exists()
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

    projection = world_projection_tool_schema(initializing=False)["function"]["parameters"]
    assert set(projection["required"]) == {"expected_version", "wardrobe", "scene"}
    assert projection["additionalProperties"] is False
    initial_projection = world_projection_tool_schema(initializing=True)["function"]["parameters"]
    assert set(initial_projection["properties"]["wardrobe"]["required"]) == {
        "upper", "lower", "legwear", "footwear", "accessories",
    }
    assert image_direction_tool_schema()["function"]["name"] == "image_direct"
    assert world_commit_tool_schema()["function"]["name"] == "world_commit"
    assert world_no_change_tool_schema()["function"]["name"] == "world_no_change"
    assert image_request_tool_schema()["function"]["name"] == "image_request"
    assert skill_load_tool_schema()["function"]["name"] == "skill_load"
    assert image_skip_tool_schema()["function"]["name"] == "image_skip"
    assert memory_propose_tool_schema()["function"]["name"] == "memory_propose"
    assert turn_complete_tool_schema()["function"]["name"] == "turn_complete"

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

    agent_prompt = (ROOT / "config" / "agent.md").read_text(encoding="utf-8")
    director_prompt = (ROOT / "config" / "image_prompting_agent.md").read_text(encoding="utf-8")
    image_skill = (ROOT / "config" / "skills" / "image_generation" / "SKILL.md").read_text(encoding="utf-8")
    assert "action" in agent_prompt and "speech" in agent_prompt and "reply_publish" in agent_prompt
    assert "world_commit" in agent_prompt and "turn_complete" in agent_prompt
    assert "skill_load(image_generation)" in agent_prompt and "image_skip" in agent_prompt
    for soul_guardrail in (
        "明确且稳定的变化证据",
        "不总结整份 Soul",
        "普通开心、生气、调情、分歧、单次请求",
        "与当前 Soul 大差不差",
        "后台 SoulAgent 独立审核",
    ):
        assert soul_guardrail in agent_prompt
    for contract in (agent_prompt, image_skill):
        assert "角色已经答应" in contract
        assert "有意义的可视变化" in contract
        assert "亲密或色情剧情" in contract
        assert "拒绝" in contract
    assert "不能改变回复" in director_prompt

    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_architecture_") as tmp:
            setup_temp_app(Path(tmp))
            assert settings.get_character_dir(CHARACTER).exists()
            proposal = queue_memory_proposal(
                CHARACTER,
                turn_id="turn_probe",
                current_evidence="[用户] 请记住我不喝咖啡。",
                arguments={
                    "category": "preference",
                    "candidate": "用户不喝咖啡",
                    "basis": "user_explicit",
                    "evidence_message_ids": ["current_turn"],
                    "review": "immediate",
                },
                allowed_evidence_ids={"current_turn"},
            )
            evidence, ids = pending_proposal_evidence(CHARACTER)
            assert proposal["proposal_id"] in ids and "用户不喝咖啡" in evidence
            mark_proposals_reviewed(
                CHARACTER, ids, result={"written": True, "reason": "committed"},
            )
            assert pending_proposal_evidence(CHARACTER) == ("", [])
    finally:
        settings.base_dir = original_base

    print("architecture smoke: ok")


if __name__ == "__main__":
    main()
