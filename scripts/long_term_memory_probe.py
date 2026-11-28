"""Offline checks for turn-based incremental long-term memory maintenance."""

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

from backend.agents.memory import MemoryAgent
from backend.config import settings
from backend.core.chat_history import append_chat_pair, write_chat_history
from backend.core.context import assemble_momo_prompt
from backend.core.long_term_memory import (
    LongTermMemoryError,
    apply_long_term_operations,
    load_long_term_snapshot,
    parse_long_term_markdown,
    save_manual_long_term,
)
from backend.core.memory_policy import (
    bump_turn_and_due_targets,
    commit_background_update,
    load_runtime_state,
    normalize_memory_settings,
    prepare_background_update,
)


class IncrementalMemoryLLM:
    def __init__(self):
        self.calls: list[dict] = []

    async def chat_prompt(self, **kwargs):
        self.calls.append(dict(kwargs))
        user = kwargs.get("user") or ""
        ids = re.findall(r'"id": "(memory_[^"]+)"', user)
        if len(self.calls) == 1:
            return json.dumps({
                "operations": [{
                    "op": "add",
                    "text": "用户明确希望长期记住暗号是蓝莓。",
                    "section": "事实与约定",
                    "importance": 5,
                    "protected": True,
                }],
            }, ensure_ascii=False)
        if len(self.calls) == 2:
            assert len(ids) >= 2
            return json.dumps({
                "operations": [{
                    "op": "merge",
                    "source_ids": ids[:2],
                    "text": "用户喜欢蓝莓甜点，也偏爱清淡饮品。",
                    "section": "用户喜好",
                    "importance": 3,
                }],
            }, ensure_ascii=False)
        return json.dumps({"operations": []}, ensure_ascii=False)


async def main():
    migrated = normalize_memory_settings({"long_term_turns_per_condense": 7})
    assert migrated["long_term_turns_per_refresh"] == 7
    assert migrated["long_term_max_tokens"] == 5000
    assert "long_term_turns_per_condense" not in migrated
    assert normalize_memory_settings({
        "long_term_turns_per_refresh": 4,
    })["long_term_turns_per_refresh"] == 4
    assert normalize_memory_settings({
        "long_term_turns_per_refresh": 0,
    })["long_term_turns_per_refresh"] == 0
    assert normalize_memory_settings({})["long_term_memory_enabled"] is False
    assert normalize_memory_settings({
        "long_term_turns_per_refresh": 4,
    })["long_term_memory_enabled"] is True
    assert normalize_memory_settings({})["vector_memory_enabled"] is False
    vector_migrated = normalize_memory_settings({"vector_recall_enabled": True})
    assert vector_migrated["vector_memory_enabled"] is True
    assert "vector_recall_enabled" not in vector_migrated

    _, paragraph_entries = parse_long_term_markdown(
        "# 记忆\n\n## 偏好\n喜欢安静。\n\n## 约定\n下次一起看雨。\n"
    )
    assert [entry["section"] for entry in paragraph_entries] == ["偏好", "约定"]

    original_base = settings.base_dir
    with tempfile.TemporaryDirectory(prefix="ai_gf_long_term_") as temp:
        root = Path(temp)
        settings.base_dir = root
        try:
            char_dir = root / "characters" / "probe"
            memory_dir = char_dir / "memory"
            memory_dir.mkdir(parents=True)
            (root / "config").mkdir(parents=True)
            (root / "config" / "settings.json").write_text(json.dumps({
                "memory": {
                    "long_term_memory_enabled": True,
                    "long_term_turns_per_refresh": 2,
                    "long_term_max_tokens": 5000,
                    "soul_turns_per_refresh": 0,
                },
            }), encoding="utf-8")
            (char_dir / "profile.json").write_text(
                json.dumps({"name": "探针"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (char_dir / "identity.md").write_text("你叫探针。", encoding="utf-8")
            (char_dir / "user.json").write_text(
                json.dumps({"user_pet_name": "测试员"}, ensure_ascii=False),
                encoding="utf-8",
            )
            long_term = memory_dir / "long_term.md"
            original_markdown = """# 探针的长期记忆

## 用户偏好
- 用户喜欢蓝莓甜点。
- 用户偏爱清淡饮品。

## 重要事件
- 两人在故事中的旧书店重逢。
- 用户约好下次一起看雨。
"""
            long_term.write_text(original_markdown, encoding="utf-8")

            write_chat_history("probe", [
                {
                    "role": "user",
                    "type": "text",
                    "content": "请一直记住，我们的暗号是蓝莓。",
                    "timestamp": "2037-08-09T10:11:12+00:00",
                    "completed": True,
                },
                {
                    "role": "assistant",
                    "type": "text",
                    "content": "好，我会记住这个暗号。",
                    "timestamp": "2037-08-09T10:12:12+00:00",
                    "completed": True,
                },
            ])
            first_plan = prepare_background_update("probe", "long_term")
            assert first_plan is not None and first_plan.bootstrapped
            assert "2037" not in first_plan.evidence and "10:11" not in first_plan.evidence

            llm = IncrementalMemoryLLM()
            first_result = await MemoryAgent(llm).condense(
                "probe",
                first_plan.evidence,
                target="long_term",
            )
            assert first_result["written"]
            first_markdown = long_term.read_text(encoding="utf-8")
            for original_fact in (
                "用户喜欢蓝莓甜点。",
                "用户偏爱清淡饮品。",
                "两人在故事中的旧书店重逢。",
                "用户约好下次一起看雨。",
            ):
                assert original_fact in first_markdown
            assert "暗号是蓝莓" in first_markdown
            assert commit_background_update(first_plan)
            assert load_runtime_state("probe")["long_term_refreshed_through_fingerprint"]
            assert prepare_background_update("probe", "long_term") is None
            assert "配置上限：5000 tokens" in llm.calls[0]["user"]
            assert "long_term.md" in llm.calls[0]["system"]
            for guardrail in (
                "默认输出空 operations",
                "未来相隔许多轮",
                "鸡毛蒜皮",
                "多次独立且一致的证据",
                "用户喜好",
                "与用户的关系",
                "重要事件",
                "事实与约定",
            ):
                assert guardrail in llm.calls[0]["system"]

            append_chat_pair("probe", "蓝莓和清淡饮品都是我一直喜欢的。", "我记得。")
            second_plan = prepare_background_update("probe", "long_term")
            assert second_plan is not None
            second_result = await MemoryAgent(llm).condense(
                "probe",
                second_plan.evidence,
                target="long_term",
            )
            assert second_result["written"]
            assert commit_background_update(second_plan)
            merged_markdown = long_term.read_text(encoding="utf-8")
            assert "用户喜欢蓝莓甜点，也偏爱清淡饮品。" in merged_markdown
            assert "旧书店重逢" in merged_markdown
            assert "下次一起看雨" in merged_markdown
            archive = (memory_dir / "long_term_archive.jsonl").read_text(encoding="utf-8")
            assert "用户喜欢蓝莓甜点。" in archive
            assert "用户偏爱清淡饮品。" in archive

            append_chat_pair("probe", "今天只是普通聊天。", "嗯。")
            third_plan = prepare_background_update("probe", "long_term")
            assert third_plan is not None
            third_result = await MemoryAgent(llm).condense(
                "probe",
                third_plan.evidence,
                target="long_term",
            )
            assert third_result["reason"] == "unchanged"
            assert "long_term" not in third_result
            assert commit_background_update(third_plan)

            protected_snapshot = load_long_term_snapshot("probe")
            protected_id = next(
                entry["id"]
                for entry in protected_snapshot["entries"]
                if "暗号是蓝莓" in entry["text"]
            )
            before_invalid = long_term.read_text(encoding="utf-8")
            try:
                apply_long_term_operations(
                    "probe",
                    protected_snapshot,
                    [{
                        "op": "archive",
                        "source_ids": [protected_id],
                        "reason": "错误地删除重要记忆",
                    }],
                    max_tokens=5000,
                )
                raise AssertionError("protected memory must not be archived")
            except LongTermMemoryError:
                pass
            assert long_term.read_text(encoding="utf-8") == before_invalid

            stale_snapshot = load_long_term_snapshot("probe")
            manual_content = before_invalid + "\n## 手工补充\n- 用户亲自编辑的事实优先。\n"
            save_manual_long_term("probe", manual_content)
            try:
                apply_long_term_operations(
                    "probe",
                    stale_snapshot,
                    [{
                        "op": "add",
                        "text": "陈旧结果不应写入。",
                        "section": "错误",
                        "importance": 3,
                    }],
                    max_tokens=5000,
                )
                raise AssertionError("stale operations must not overwrite a manual edit")
            except LongTermMemoryError as exc:
                assert str(exc) == "stale_long_term"
            assert long_term.read_text(encoding="utf-8") == manual_content
            assert "manual_replacement" in (
                memory_dir / "long_term_archive.jsonl"
            ).read_text(encoding="utf-8")
            cursor_before_pause = load_runtime_state("probe").get(
                "long_term_refreshed_through_fingerprint"
            )

            settings.settings_file.write_text(json.dumps({
                "memory": {
                    "long_term_memory_enabled": False,
                    "long_term_turns_per_refresh": 1,
                    "soul_turns_per_refresh": 0,
                },
            }), encoding="utf-8")
            append_chat_pair("probe", "关闭期间的新事实。", "不会进入长期记忆。")
            assert prepare_background_update("probe", "long_term") is None
            assert "long_term" not in bump_turn_and_due_targets("probe")
            assert load_runtime_state("probe").get(
                "long_term_refreshed_through_fingerprint"
            ) == cursor_before_pause
            assert load_runtime_state("probe").get("long_term_backfill_needed") is True
            disabled_result = await MemoryAgent(llm).condense(
                "probe", "关闭期间的证据", target="long_term"
            )
            assert disabled_result["reason"] == "disabled"
            disabled_prompt = assemble_momo_prompt(
                "probe",
                "继续聊天",
                chat_history="用户：最近的完整对话",
            )
            assert "用户亲自编辑的事实优先" not in disabled_prompt

            settings.settings_file.write_text(json.dumps({
                "memory": {
                    "long_term_memory_enabled": True,
                    "long_term_turns_per_refresh": 1,
                    "soul_turns_per_refresh": 0,
                },
            }), encoding="utf-8")
            resumed_plan = prepare_background_update("probe", "long_term")
            assert resumed_plan is not None
            assert "关闭期间的新事实" in resumed_plan.evidence

            print("long-term memory probe: ok")
        finally:
            settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
