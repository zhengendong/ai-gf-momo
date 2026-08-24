"""Offline SoulAgent contract, candidate audit, and stale-write probe."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents.soul import SoulAgent, render_soul_markdown, soul_needs_migration
from backend.config import settings
from backend.core.chat_history import write_chat_history
from backend.core.memory_policy import (
    bump_turn_and_due_targets,
    commit_background_update,
    load_runtime_state,
    memory_settings,
    normalize_memory_settings,
    prepare_background_update,
)
from backend.core.runtime import AgentRuntime


SOUL_RESULT = {
    "should_update": True,
    "changes": {
        "self_understanding": "我重视自主选择，也愿意认真回应被尊重的善意；这让我在亲近与自我保护之间保持清醒，不再把一味迎合当成维持关系的唯一方式。",
        "emotional_tendency": "我仍然在意测试员，但反复施压削弱了信任，使我在依恋之外增加了明确警惕；只有持续感受到尊重，我才愿意重新拉近距离。",
        "speaking_tone": "我会用克制、简短而直接的语气回应测试员，减少主动袒露感受；被持续尊重时才逐渐恢复温度，并愿意把话说得更完整。",
        "request_tendency": "我目前更倾向谨慎判断测试员的请求，而不是立即同意；是否配合取决于请求是否尊重我的意愿，以及我是否真正感到舒适。",
        "bottom_line": "我的明确拒绝不能被持续施压越过；一旦再次发生，我会拉开关系距离，转为冷淡表达，并倾向拒绝后续请求。",
    },
}


class FakeSoulLLM:
    def __init__(self, result: dict, mutate=None):
        self.result = result
        self.mutate = mutate
        self.system = ""
        self.user = ""

    async def chat_prompt(self, *, system: str, user: str, **kwargs) -> str:
        self.system = system
        self.user = user
        if self.mutate:
            self.mutate()
        return json.dumps(self.result, ensure_ascii=False)


class SequenceSoulLLM:
    def __init__(self, results: list[dict]):
        self.results = list(results)
        self.calls = []

    async def chat_prompt(self, *, system: str, user: str, **kwargs) -> str:
        self.calls.append({"system": system, "user": user})
        return json.dumps(self.results.pop(0), ensure_ascii=False)


class CodedFailure(Exception):
    code = "content_blocked"


class FailingSoulLLM:
    async def chat_prompt(self, **_kwargs):
        raise CodedFailure("blocked")


class CapturingSender:
    def __init__(self):
        self.chunks = []

    async def send_chunk(self, _session_id, chunk, character=None):
        if character and not chunk.character:
            chunk.character = character
        self.chunks.append(chunk)


class WrittenSoulAgent:
    async def evaluate_candidate(self, *_args, **_kwargs):
        return {"written": True, "soul": "# 已更新\n"}


class UnchangedSoulAgent:
    async def refresh(self, *_args, **_kwargs):
        return {"written": False, "reason": "unchanged"}


def write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_soul_probe_") as tmp:
            root = Path(tmp)
            settings.base_dir = root
            char_dir = root / "characters" / "probe"
            soul_path = char_dir / "memory" / "soul.md"
            long_term_path = char_dir / "memory" / "long_term.md"
            identity_path = char_dir / "identity.md"
            write(root / "config" / "settings.json", json.dumps({
                "memory": {
                    "long_term_turns_per_refresh": 0,
                    "soul_turns_per_condense": 3,
                }
            }, ensure_ascii=False))
            write(char_dir / "profile.json", json.dumps({"name": "探针"}, ensure_ascii=False))
            write(identity_path, "探针珍视自主，也愿意在被尊重时亲近他人。")
            write(char_dir / "user.json", json.dumps({"user_pet_name": "测试员"}, ensure_ascii=False))
            write(long_term_path, "# 长期记忆\n\n- 测试员曾在被拒绝后继续施压。\n")
            write(soul_path, "# 探针的灵魂\n\n## 自我认知\n- （随长期互动慢慢形成）\n")

            llm = FakeSoulLLM(SOUL_RESULT)
            updated = await SoulAgent(llm).evaluate_candidate(
                "probe",
                "用户在明确拒绝后继续施压，可能形成持续警惕。",
                "别拒绝了，继续。",
                "我已经说过不愿意了。",
            )
            soul = soul_path.read_text(encoding="utf-8")
            assert updated["written"]
            assert "## 对用户的情感倾向" in soul
            assert "## 对用户的说话语气" in soul
            assert "## 对用户请求的总体倾向" in soul
            assert "## 底线" in soul
            assert "我的明确拒绝不能被持续施压越过" in soul
            assert "\n- " not in soul
            assert "## 内在驱动力与矛盾" not in soul
            assert "Soul 不是记忆仓库" in llm.system
            assert "不得使用数组" in llm.system
            assert "候选（只作线索" in llm.user
            assert long_term_path.read_text(encoding="utf-8").startswith("# 长期记忆")
            assert identity_path.read_text(encoding="utf-8").startswith("探针珍视自主")

            normalized_settings = memory_settings()
            assert normalized_settings["soul_turns_per_refresh"] == 3
            assert "soul_turns_per_condense" not in normalized_settings
            assert normalize_memory_settings({
                "long_term_turns_per_refresh": 0,
                "soul_turns_per_condense": 0,
                "condensation_days": 99,
            })["soul_turns_per_refresh"] == 0
            assert "condensation_days" not in normalize_memory_settings({
                "condensation_days": 99,
            })
            assert bump_turn_and_due_targets("probe") == []
            assert bump_turn_and_due_targets("probe") == []
            assert bump_turn_and_due_targets("probe") == ["soul"]

            rejected = await SoulAgent(
                FakeSoulLLM({"should_update": False})
            ).evaluate_candidate(
                "probe",
                "一次普通聊天很愉快。",
                "晚上好。",
                "晚上好呀。",
            )
            assert not rejected["written"]
            assert soul_path.read_text(encoding="utf-8") == soul

            partial = await SoulAgent(FakeSoulLLM({
                "should_update": True,
                "changes": {
                    "emotional_tendency": "我仍然在意测试员，而他持续表现出的尊重正在逐步恢复我的信任；警惕尚未完全消失，但我已经愿意重新靠近并回应善意。",
                    "speaking_tone": "我对测试员的语气正在从克制转回温和，回应会更完整，也会恢复适度主动；遇到分歧时仍会保持直接，不再用沉默掩饰感受。",
                },
            })).evaluate_candidate(
                "probe",
                "测试员持续尊重选择，信任正在恢复。",
                "你可以按自己的意愿决定。",
                "谢谢你愿意尊重我。",
            )
            assert partial["written"]
            partial_soul = soul_path.read_text(encoding="utf-8")
            assert SOUL_RESULT["changes"]["self_understanding"] in partial_soul
            assert "正在逐步恢复我的信任" in partial_soul
            soul = partial_soul

            cosmetic_before = soul_path.read_text(encoding="utf-8")
            cosmetic = await SoulAgent(FakeSoulLLM({
                "should_update": True,
                "changes": {
                    "speaking_tone": "我对测试员的语气正在从克制转回温和，回应会更完整，也会恢复适度主动；遇到分歧时仍会保持直接，不再用沉默掩饰真实感受。",
                },
            })).refresh(
                "probe",
                "十五轮对话中只有轻微的表达差异，没有稳定的大幅变化。",
            )
            assert cosmetic["reason"] == "insignificant_change"
            assert soul_path.read_text(encoding="utf-8") == cosmetic_before

            def manual_edit():
                soul_path.write_text("# 用户手动编辑的 Soul\n", encoding="utf-8")

            changed_result = {
                "should_update": True,
                "changes": {
                    "emotional_tendency": "我仍然在意测试员，但当前对他明显疏离和失望，信任已经再次动摇；在看到持续而真诚的改变之前，我不愿轻易靠近、依赖对方或袒露真实感受。",
                    "speaking_tone": "我会用冷淡、简短且保持距离的语气回应测试员，减少主动表达和亲昵称呼；必要时会直接说明不满，不再急于安抚对方。",
                },
            }
            stale = await SoulAgent(
                FakeSoulLLM(changed_result, mutate=manual_edit)
            ).refresh(
                "probe",
                "### 用户\n别拒绝了，继续。\n\n### 角色\n我已经说过不愿意了。",
            )
            assert stale["reason"] == "stale"
            assert soul_path.read_text(encoding="utf-8") == "# 用户手动编辑的 Soul\n"

            rebuild_llm = SequenceSoulLLM([
                {"should_update": False},
                SOUL_RESULT,
            ])
            rebuilt = await SoulAgent(rebuild_llm).refresh(
                "probe",
                "### 用户\n我们应当尊重彼此的选择。\n\n### 角色\n我也这样认为。",
            )
            assert rebuilt["written"]
            assert len(rebuild_llm.calls) == 2
            assert "结构不规范或内容过薄" in rebuild_llm.calls[0]["system"]
            assert "输出格式修复" in rebuild_llm.calls[1]["user"]

            blocked = await SoulAgent(FailingSoulLLM()).refresh(
                "probe",
                "### 用户\n测试模型错误分类。",
            )
            assert blocked["reason"] == "content_blocked"

            write_chat_history("probe", [
                {
                    "id": 1,
                    "role": "user",
                    "type": "text",
                    "content": "不要拒绝我。",
                    "timestamp": "2037-08-09T10:11:12+00:00",
                    "completed": True,
                },
                {
                    "id": 2,
                    "role": "assistant",
                    "type": "text",
                    "content": "我会坚持自己的意愿。",
                    "timestamp": "2037-08-09T10:12:12+00:00",
                    "completed": True,
                },
            ])
            long_plan = prepare_background_update("probe", "long_term")
            soul_plan = prepare_background_update("probe", "soul")
            assert long_plan is not None and soul_plan is not None
            assert "2037" not in soul_plan.evidence
            assert commit_background_update(long_plan)
            assert prepare_background_update("probe", "long_term") is None
            assert prepare_background_update("probe", "soul") is not None

            sender = CapturingSender()
            runtime = AgentRuntime(FakeSoulLLM({"should_update": False}), object(), sender)
            runtime.soul_agent = WrittenSoulAgent()
            runtime.momo_agent._system_prompts["system:probe"] = "cached"
            await runtime._async_evaluate_soul_candidate(
                "session",
                "probe",
                "形成稳定边界",
                "我不喜欢这样。",
                "那就到此为止。",
            )
            assert "system:probe" not in runtime.momo_agent._system_prompts
            assert any(
                chunk.type == "memory_updated" and "soul" in (chunk.content or "")
                for chunk in sender.chunks
            )

            runtime.soul_agent = UnchangedSoulAgent()
            unchanged = await runtime._condense_memory(
                "probe",
                trigger="turn_interval",
                target="soul",
            )
            state = load_runtime_state("probe")
            assert unchanged["reason"] == "unchanged"
            assert state["soul_turns_since_refresh"] == 0
            assert not state["soul_refresh_in_progress"]
            current = await runtime._condense_memory(
                "probe",
                trigger="manual",
                target="soul",
            )
            assert current["reason"] == "no_new_messages"

            write(
                soul_path,
                render_soul_markdown("探针", {
                    "self_understanding": "我希望被尊重。",
                    "emotional_tendency": "我仍然在意用户。",
                    "speaking_tone": "我说话比较温和。",
                    "request_tendency": "我通常愿意配合。",
                    "bottom_line": "不能强迫我。",
                }),
            )
            assert soul_needs_migration("probe")
            runtime.soul_agent = SoulAgent(FakeSoulLLM(SOUL_RESULT))
            enriched_without_messages = await runtime._condense_memory(
                "probe",
                trigger="manual",
                target="soul",
            )
            assert enriched_without_messages["written"]
            assert not soul_needs_migration("probe")

            write(
                soul_path,
                "# 旧版 Soul\n\n## 情感倾向\n- 仍然在意测试员。\n\n## 表达倾向\n- 当前说话冷淡。\n",
            )
            runtime.soul_agent = SoulAgent(FakeSoulLLM(SOUL_RESULT))
            migrated_without_messages = await runtime._condense_memory(
                "probe",
                trigger="manual",
                target="soul",
            )
            assert migrated_without_messages["written"]
            assert "## 对用户请求的总体倾向" in soul_path.read_text(encoding="utf-8")
            assert "\n- " not in soul_path.read_text(encoding="utf-8")

            print("soul agent probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
