"""Offline probe for configurable turn-based rolling context summaries."""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.agents.momo import MomoAgent
from backend.core.chat_history import (
    append_chat_pair,
    chat_archive_status,
    ensure_chat_archive,
    read_chat_archive,
    read_chat_history,
    write_chat_history,
)
from backend.core.context import load_conversation_summary
from backend.core.memory_policy import (
    commit_context_compression,
    context_turn_progress,
    load_runtime_state,
    normalize_context_settings,
    prepare_context_compression,
    prepare_context_window,
    prepare_vector_backfill,
)
from backend.core.runtime import AgentRuntime


class SummaryLLM:
    def __init__(self):
        self.calls = []

    async def chat_prompt(self, **kwargs):
        self.calls.append(kwargs)
        return """## 已发生的关键剧情
旧剧情已经压缩；关键事件和因果得到保留。
## 关键认知与信息
人物纠正了此前的误解。
## 未完成事项
仍有一项约定等待完成。
## 摘要边界状态
双方已经恢复平静，准备继续交谈。"""


class NullSender:
    async def send_chunk(self, *args, **kwargs):
        return None


def make_turns(count: int, start: int = 0) -> list[dict]:
    messages = []
    for index in range(start, start + count):
        messages.extend((
            {"id": f"user-{index}", "role": "user", "type": "text", "content": f"用户第{index}轮"},
            {"id": f"assistant-{index}", "role": "assistant", "type": "reply", "content": f"角色第{index}轮"},
        ))
    return messages


async def main():
    original_base = settings.base_dir
    with tempfile.TemporaryDirectory() as temp:
        settings.base_dir = Path(temp)
        try:
            settings.config_dir.mkdir(parents=True)
            settings.settings_file.write_text(json.dumps({"context": {
                "max_tokens": 8000,
                "history_turns_before_compression": 5,
                "history_turns_to_keep": 2,
            }}), encoding="utf-8")
            settings.get_memory_dir("probe").mkdir(parents=True)

            four_turns = make_turns(4)
            write_chat_history("probe", four_turns)
            assert prepare_context_compression("probe", "角色", "用户") is None
            assert context_turn_progress("probe") == {
                "completed_turns": 4,
                "trigger_turns": 5,
                "keep_turns": 2,
                "remaining_turns": 1,
            }
            below_trigger = await prepare_context_window(
                None, "probe", "角色", "用户", "当前消息", "系统提示",
                all_messages=read_chat_history("probe", repair=False),
            )
            assert "用户第0轮" in below_trigger.chat_history
            assert "角色第3轮" in below_trigger.chat_history

            five_turns = make_turns(5)
            write_chat_history("probe", five_turns)
            # Preparing a live request never compresses or truncates history.
            live_window = await prepare_context_window(
                None, "probe", "角色", "用户", "当前消息", "系统提示",
                all_messages=read_chat_history("probe", repair=False),
            )
            assert "用户第0轮" in live_window.chat_history
            assert "角色第4轮" in live_window.chat_history

            plan = prepare_context_compression("probe", "角色", "用户")
            assert plan is not None
            assert plan.message_count == 6
            assert "用户第0轮" in plan.turns_to_compress
            assert "角色第2轮" in plan.turns_to_compress
            assert "用户第3轮" not in plan.turns_to_compress

            llm = SummaryLLM()
            runtime = AgentRuntime(llm, None, NullSender())
            assert await runtime._compress_context_plan(plan)
            state = load_runtime_state("probe")
            assert state["conversation_summary"].startswith("## 已发生的关键剧情")
            assert "旧剧情已经压缩" in state["conversation_summary"]
            assert state["compressed_message_count"] == 6
            assert state["compressed_through_fingerprint"] == plan.through_fingerprint
            assert "旧剧情已经压缩" in load_conversation_summary("probe")
            assert context_turn_progress("probe")["completed_turns"] == 2

            next_window = await prepare_context_window(
                None, "probe", "角色", "用户", "下一条消息", "系统提示",
                all_messages=read_chat_history("probe", repair=False),
            )
            assert next_window.summary.startswith("## 已发生的关键剧情")
            assert "用户第0轮" not in next_window.chat_history
            assert "用户第3轮" in next_window.chat_history
            assert "角色第4轮" in next_window.chat_history
            assert not commit_context_compression(plan, "过期任务不应覆盖新摘要")

            # The two retained turns plus three new turns reach the configured
            # trigger again; the oldest three are rolled into the summary.
            write_chat_history("probe", five_turns + make_turns(3, start=5))
            rolling_plan = prepare_context_compression("probe", "角色", "用户")
            assert rolling_plan is not None
            assert rolling_plan.message_count == 6
            assert "用户第3轮" in rolling_plan.turns_to_compress
            assert "角色第5轮" in rolling_plan.turns_to_compress
            assert "用户第6轮" not in rolling_plan.turns_to_compress

            # Openings/transitions are assistant-only narrative turns; an
            # unfinished user message does not close a turn.
            write_chat_history("opening", [
                {"role": "assistant", "type": "reply", "content": "开场"},
                {"role": "user", "type": "text", "content": "第一问"},
                {"role": "assistant", "type": "reply", "content": "第一答"},
                {"role": "user", "type": "text", "content": "尚未回答"},
            ])
            assert prepare_context_compression("opening", "角色", "用户") is None

            migrated = normalize_context_settings({"max_tokens": 70000, "compress_at": 0.75})
            assert migrated["history_turns_before_compression"] == 50
            assert migrated["history_turns_to_keep"] == 20
            assert "compress_at" not in migrated
            assert "max_tokens" not in migrated
            try:
                normalize_context_settings({
                    "history_turns_before_compression": 10,
                    "history_turns_to_keep": 10,
                }, strict=True)
            except ValueError:
                pass
            else:
                raise AssertionError("invalid turn settings must be rejected")

            oversized = [{"role": "user", "content": "超出窗口" * 2000}]
            oversized_usage = MomoAgent._measure_context(oversized, [])
            assert oversized_usage["used_tokens"] > 0
            assert "max_tokens" not in oversized_usage
            assert oversized_usage["estimated"] is True
            assert len(llm.calls) == 1
            assert llm.calls[0]["max_tokens"] == plan.summary_max_tokens
            assert "事实压缩器" in llm.calls[0]["system"]
            assert "## 未完成事项" in llm.calls[0]["system"]
            assert "只用于去重" in llm.calls[0]["user"]

            write_chat_history("archive", [])
            append_chat_pair("archive", "第一轮", "第一个动作" + "\n\n" + "第一句台词")
            append_chat_pair("archive", "第二轮", "第二个动作" + "\n\n" + "第二句台词")
            first_archive_state = ensure_chat_archive("archive")
            assert first_archive_state["message_count"] == 4
            assert len(read_chat_archive("archive")) == 4
            assert ensure_chat_archive("archive")["message_count"] == 4

            settings.settings_file.write_text(json.dumps({
                "context": {
                    "max_tokens": 8000,
                    "history_turns_before_compression": 5,
                    "history_turns_to_keep": 2,
                },
                "memory": {
                    "vector_memory_enabled": True,
                    "long_term_memory_enabled": False,
                },
            }), encoding="utf-8")
            vector_plan = prepare_vector_backfill("archive")
            assert vector_plan is not None
            assert len(vector_plan.records) == 2
            assert all(record["id"].startswith("turn_") for record in vector_plan.records)
            assert chat_archive_status("archive")["message_count"] == 4
            print("context compression probe: ok")
        finally:
            settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
