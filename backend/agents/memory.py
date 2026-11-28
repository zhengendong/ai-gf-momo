"""Background factual-memory review and incremental maintenance."""

from __future__ import annotations

import json
import logging
from copy import deepcopy

from ..config import settings
from ..core.compressor import compress_conversation, strip_model_thinking
from ..core.context import get_character_name, load_identity, render_user_profile
from ..core.long_term_memory import (
    LongTermMemoryError,
    apply_long_term_operations,
    load_long_term_snapshot,
    public_active_entries,
)
from ..core.memory_policy import memory_settings

logger = logging.getLogger(__name__)

LONG_TERM_SECTIONS = (
    "用户喜好",
    "与用户的关系",
    "重要事件",
    "事实与约定",
)


class MemoryAgent:
    """Maintain factual long-term memory from each turn-based evidence window."""

    def __init__(self, llm_client):
        self.llm = llm_client

    async def compress_history(
        self,
        old_summary: str,
        turns_to_compress: str,
        max_summary_tokens: int,
        long_term: str = "",
        world_available: bool = True,
    ) -> str:
        """Merge history leaving the full context window into its rolling summary."""
        return await compress_conversation(
            self.llm,
            old_summary,
            turns_to_compress,
            max_summary_tokens,
            long_term,
            world_available,
        )

    async def condense(
        self,
        character: str,
        source_content: str,
        target: str = "long_term",
    ) -> dict:
        """Review new dialogue and maintain active memory with bounded operations."""
        if target not in ("long_term", "memory", "long-term", "longterm"):
            logger.warning("MemoryAgent rejected non-memory target: %s", target)
            return {"written": False, "reason": "invalid_target"}
        source_content = str(source_content or "").strip()
        if not memory_settings().get("long_term_memory_enabled", False):
            return {"written": False, "reason": "disabled"}
        if not source_content:
            return {"written": False, "reason": "no_new_messages"}

        char_name = get_character_name(character)
        identity = load_identity(character)
        user_profile = render_user_profile(character)
        snapshot = load_long_term_snapshot(character)
        max_tokens = int(memory_settings()["long_term_max_tokens"])
        active_entries = public_active_entries(snapshot)

        system = f"""你是后台 MemoryAgent，不参与角色对话。当前角色是：{char_name}。

你在每次按回合触发的刷新中维护一份简洁、易读、可手工编辑的 Markdown 长期记忆。只输出增量操作，不能返回或重写整份 long_term.md。

长期记忆准入原则：
- identity.md 是固定身份，只作判断依据；user.json 只描述用户。
- 默认输出空 operations。周期刷新只是检查有没有值得长期保留的内容，不是每次都要找东西写入。
- 对每条候选先问：如果这条内容从近期对话消失，未来相隔许多轮再次互动时，缺少它是否会让角色明显误解用户、违背重要约定，或破坏关键剧情连续性？答案不是明确的“会”，就不写入。
- 只允许维护以下四类内容，section 必须严格使用对应栏目名：
  1. 用户喜好：用户明确表达的长期喜好或厌恶；从行为推断时必须有多次独立且一致的证据。
  2. 与用户的关系：真正改变双方关系阶段、信任或关系定位的里程碑；普通情绪波动不属于关系变化。
  3. 重要事件：已经发生、隔很多轮后仍不可忽略，而且忘记会破坏剧情因果或关系理解的事件。
  4. 事实与约定：用户明确提供的稳定事实，以及长期有效的约定、承诺、边界和跨多轮未完成安排。
- 单次明确陈述可以证明用户自己的稳定资料、长期偏好或“请记住”的内容。由行为推断出的偏好或模式必须有多次独立且一致的证据；不得从一次行为、一次选择或角色自己的猜测推导长期事实。
- 以下内容不得写入：问候和普通闲聊；一次性动作、玩笑、调情、色情细节或剧情台词；某一刻的情绪、欲望、身体感受和临时想法；当前服饰、裸露、姿势、手持物、地点、环境和故事时刻；角色本轮如何回应；很快会失效的安排；无需记住也能由 Identity、Soul、World 或近期对话直接得出的内容。
- “今天吃了什么”“刚才做了什么”“这一次喜欢或拒绝了什么”“当前穿什么、在哪里、什么姿势”等鸡毛蒜皮的连续性由近期历史和 World 负责，不进入长期记忆。
- 人格自我认知、对用户的情感、说话语气、请求倾向和底线属于 Soul，不写入长期记忆。
- 每条记忆只表达一个核心结论，使用简洁自然的中文事实句，不写事件流水账、分析过程或大段剧情摘要。
- 当前活跃记忆默认保留；最近材料没有提到旧记忆，不代表旧记忆失效。
- 新内容与旧内容重复时使用 merge；事实后来变化或被明确纠正时使用 revise，只保留当前有效结论，不能让互相矛盾的新旧版本同时存在。
- 约定已经完成或失效时应 revise、merge 或 archive；只有完成结果本身成为重要事件或关系里程碑时才继续保留。
- 接近容量时合并重复和同一事件的细节；低价值细节只有 importance 不高于 2 且未保护时才可 archive。
- 重要承诺、明确要求记住的内容、关系里程碑和未完成安排应提高 importance；importance=5 自动保护。
- 不使用现实技术日期或时间，只保留对话明确出现的故事时间和故事先后。
- 判断顺序：先判断是否属于四类，再判断隔很多轮后缺少它是否会造成明显误解，然后检查现有记忆是否已经表达。无需调整时必须输出空 operations。

示例：
- “用户明确说自己一直喜欢蓝莓甜点”可以写入“用户喜好”；“用户今天点了一次蓝莓蛋糕”不能据此推断长期喜好。
- “双方明确确立恋爱关系”可以写入“与用户的关系”；一次调情、争吵或短暂亲近不能单独写入。
- “一次事件永久改变了双方对彼此的理解”可以写入“重要事件”；普通约会、换装、亲密过程和日常小插曲不写入。
- “双方约定以后共同完成某件重要事情”可以写入“事实与约定”；很快失效的临时安排不写入。

输出严格 JSON：
{{
  "operations": [
    {{
      "op": "add",
      "text": "新记忆",
      "section": "用户喜好",
      "importance": 1,
      "protected": false
    }},
    {{
      "op": "revise",
      "source_id": "memory_id",
      "text": "修正后的记忆",
      "importance": 3
    }},
    {{
      "op": "merge",
      "source_ids": ["memory_id_1", "memory_id_2"],
      "text": "保留核心事实的合并总结",
      "section": "事实与约定",
      "importance": 3
    }},
    {{
      "op": "archive",
      "source_ids": ["memory_id"],
      "reason": "被更完整记忆覆盖的低价值细节"
    }}
  ]
}}

只使用需要的操作；每次最多处理少量相关记忆。只输出 JSON。"""

        user = f"""## identity.md（只读）
{identity or "（空）"}

## user.json（只读）
{user_profile or "（空）"}

## 活跃长期记忆容量
- 当前估算：{snapshot["tokens"]} tokens
- 配置上限：{max_tokens} tokens

## 当前活跃记忆
{json.dumps(active_entries, ensure_ascii=False, indent=2)}

## 游标后的已完成对话
{source_content}

请结合新旧内容和容量，输出本次必要的增量操作。"""

        try:
            raw = await self.llm.chat_prompt(system=system, user=user)
            text = strip_model_thinking(raw)
            if text.startswith("```"):
                lines = text.split("\n")
                text = "\n".join(lines[1:-1]) if len(lines) > 2 else text
            parsed = json.loads(self._extract_json_object(text))
            if not isinstance(parsed, dict):
                return {"written": False, "reason": "invalid_output"}
            operations = parsed.get("operations")
            if not isinstance(operations, list):
                return {"written": False, "reason": "invalid_output"}
            operations = self._sanitize_operations(character, char_name, operations)
            result = apply_long_term_operations(
                character,
                snapshot,
                operations,
                max_tokens=max_tokens,
            )
            if result.get("written"):
                logger.info(
                    "long_term.md incrementally updated (%s): operations=%s tokens=%s/%s",
                    character,
                    result.get("operation_count"),
                    result.get("tokens"),
                    max_tokens,
                )
            return result
        except LongTermMemoryError as exc:
            reason = "stale_long_term" if str(exc) == "stale_long_term" else "invalid_operations"
            logger.warning("Long-term memory operations rejected for %s: %s", character, exc)
            return {"written": False, "reason": reason}
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.warning("Long-term memory output invalid for %s: %s", character, exc)
            return {"written": False, "reason": "invalid_output"}
        except Exception as exc:
            logger.error("长期记忆刷新失败: %s", exc)
            return {"written": False, "reason": "error"}

    @staticmethod
    def _extract_json_object(text: str) -> str:
        value = str(text or "").strip()
        start = value.find("{")
        end = value.rfind("}")
        if start >= 0 and end > start:
            return value[start:end + 1]
        return value

    def _sanitize_operations(
        self,
        character: str,
        char_name: str,
        operations: list,
    ) -> list[dict]:
        known_names = set()
        if settings.characters_dir.exists():
            for item in settings.characters_dir.iterdir():
                if not item.is_dir():
                    continue
                try:
                    known_names.add(get_character_name(item.name))
                except Exception:
                    known_names.add(item.name)
        known_names.discard(char_name)
        known_names.discard(character)

        cleaned = []
        for value in operations:
            if not isinstance(value, dict):
                cleaned.append(value)
                continue
            operation = deepcopy(value)
            section = operation.get("section")
            if section is not None and str(section).strip() not in LONG_TERM_SECTIONS:
                raise ValueError(
                    "section must be one of: " + ", ".join(LONG_TERM_SECTIONS)
                )
            if operation.get("op") == "add" and not section:
                raise ValueError("add.section is required")
            text = operation.get("text")
            if isinstance(text, str):
                kept = [
                    line
                    for line in text.splitlines()
                    if not self._is_identity_conflict(line, known_names)
                ]
                operation["text"] = "\n".join(kept).strip()
            cleaned.append(operation)
        return cleaned

    @staticmethod
    def _is_identity_conflict(line: str, other_names: set[str]) -> bool:
        text = str(line or "").strip()
        if not text or not other_names:
            return False
        identity_markers = ("我是", "我叫", "你是", "她是", "角色是", "名字是")
        return (
            any(marker in text for marker in identity_markers)
            and any(name and name in text for name in other_names)
        )
