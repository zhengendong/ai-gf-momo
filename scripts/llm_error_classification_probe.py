"""Offline checks for safe Momo/LLM failure classification."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.momo import MomoAgent, MomoOutputError
from backend.core.runtime import AgentRuntime
from backend.services.llm import LLMServiceError, classify_http_failure, visible_model_feedback
from backend.services.llm_compat import shape_tool_call_payload
from scripts.runtime_conversation_probe import native_tool_message


def main():
    assert classify_http_failure(429, "rate limit exceeded") == "rate_limited"
    assert classify_http_failure(503, "temporarily unavailable") == "provider_unavailable"
    assert classify_http_failure(403, "content_policy_violation") == "content_blocked"
    assert classify_http_failure(422, "maximum context length exceeded") == "context_rejected"
    assert classify_http_failure(401, "invalid api key") == "authentication_failed"
    assert classify_http_failure(422, "invalid request body") == "request_rejected"
    feedback = visible_model_feedback({
        "role": "assistant",
        "content": "<think>不应出现在日志中的推理</think>工具参数有误",
        "reasoning_content": "隐藏推理",
        "tool_calls": [{
            "function": {"name": "turn_respond", "arguments": "{broken"},
        }],
    })
    assert feedback["content"] == "工具参数有误"
    assert "reasoning_content" not in feedback
    assert feedback["tool_calls"][0]["function"]["arguments"] == "{broken"

    agent = MomoAgent(None)
    parse = lambda message: agent._parse_response(
        message, interaction_mode="chat", image_generation_enabled=True,
    )
    try:
        parse({"content": "I cannot help with that because of the safety policy."})
    except MomoOutputError as error:
        assert error.code == "content_blocked"
    else:
        raise AssertionError("policy refusal must be classified")

    try:
        parse({"content": "<think>模型认为连续性性描述或强迫型描述需要拒绝回复。</think>"})
    except MomoOutputError as error:
        assert error.code == "content_blocked"
    else:
        raise AssertionError("think-only policy refusal must never become a role reply")

    try:
        parse({"content": "这不是工具调用"})
    except MomoOutputError as error:
        assert error.code == "output_format_invalid"
    else:
        raise AssertionError("plain model text must be classified as a format error")

    try:
        parse({})
    except MomoOutputError as error:
        assert error.code == "output_format_invalid"
    else:
        raise AssertionError("empty model content must be classified as a format error")

    try:
        parse({"content": json.dumps({"reply": "旧回复协议"}, ensure_ascii=False)})
    except MomoOutputError as error:
        assert error.code == "output_format_invalid"
    else:
        raise AssertionError("legacy reply JSON must not be accepted")

    native = parse(native_tool_message({"tool": "turn_respond", "arguments": {
        "action": "她安静地坐着。", "speech": "我在听。", "image_intent": False,
        "soul_candidate": None, "persist_context": True,
    }}))
    assert native.speech == "我在听。"

    base_payload = {"model": "probe", "messages": [], "tools": []}
    deepseek = shape_tool_call_payload(base_payload, {
        "provider": "deepseek",
        "base_url": "https://api.deepseek.com",
    })
    assert "tool_choice" not in deepseek
    assert "reasoning_split" not in deepseek
    minimax = shape_tool_call_payload(base_payload, {
        "provider": "minimax",
        "base_url": "https://api.minimaxi.com/v1",
    })
    assert minimax["tool_choice"] == "required"
    assert minimax["reasoning_split"] is True
    custom = shape_tool_call_payload(base_payload, {"provider": "custom"})
    assert custom["tool_choice"] == "required"
    override = shape_tool_call_payload(base_payload, {
        "provider": "custom",
        "tool_calling": {"tool_choice_mode": "omit", "thinking_mode": "disabled"},
    })
    assert "tool_choice" not in override
    assert override["thinking"] == {"type": "disabled"}

    try:
        message = native_tool_message({"tool": "turn_respond", "arguments": {}})
        message["tool_calls"].append(native_tool_message({
            "tool": "turn_respond",
            "arguments": {},
        })["tool_calls"][0])
        parse(message)
    except MomoOutputError as error:
        assert error.code == "output_format_invalid"
    else:
        raise AssertionError("multiple tool calls must not be accepted")

    try:
        malformed = native_tool_message({"tool": "turn_respond", "arguments": {}})
        malformed["tool_calls"][0]["function"]["arguments"] = "{broken"
        parse(malformed)
    except MomoOutputError as error:
        assert error.code == "output_format_invalid"
    else:
        raise AssertionError("malformed native tool arguments must not be accepted")

    assert "安全策略" in AgentRuntime._momo_error_message(
        LLMServiceError("content_blocked", "blocked")
    )
    assert "限流" in AgentRuntime._momo_error_message(
        LLMServiceError("rate_limited", "limited")
    )
    assert "格式异常" in AgentRuntime._momo_error_message(
        MomoOutputError("output_format_invalid", "invalid")
    )
    print("llm error classification probe: ok")


if __name__ == "__main__":
    main()
