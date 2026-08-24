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


class MemoryAgent:
    """Maintain factual long-term memory from each turn-based evidence window."""

    def __init__(self, llm_client):
        self.llm = llm_client

    async def compress_history(
        self,
        old_summary: str,
        turns_to_compress: str,
        max_summary_tokens: int,
    ) -> str:
        """Merge history leaving the full context window into its rolling summary."""
        return await compress_conversation(
            self.llm,
            old_summary,
            turns_to_compress,
            max_summary_tokens,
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
        if not source_content:
            return {"written": False, "reason": "no_new_messages"}

        char_name = get_character_name(character)
        identity = load_identity(character)
        user_profile = render_user_profile(character)
        snapshot = load_long_term_snapshot(character)
        max_tokens = int(memory_settings()["long_term_max_tokens"])
        active_entries = public_active_entries(snapshot)

        system = f"""你是后台 MemoryAgent，不参与角色对话。当前角色是：{char_name}。

你在每次按回合触发的刷新中，同时维护新增事实、旧记忆合并和活跃容量。只输出增量操作，不能返回或重写整份 long_term.md。

长期记忆准入原则：
- identity.md 是固定身份，只作判断依据；user.json 只描述用户。
- 默认输出空 operations。周期刷新只是检查有没有值得长期保留的内容，不是每次都要找东西写入。
- 对每条候选先问：如果这条内容从近期对话消失，未来相隔许多轮再次互动时，缺少它是否会让角色明显误解用户、违背重要约定，或破坏关键剧情连续性？答案不是明确的“会”，就不写入。
- 只允许维护：用户明确要求长期记住的信息；用户直接明确表达的稳定身份事实或长期偏好；对未来仍有效的重要边界、承诺和未完成安排；关系性质或关键剧情发生不可忽略的里程碑；在多次独立互动中反复出现、足以证明稳定模式的事实。
- 单次明确陈述可以证明用户自己的稳定资料、长期偏好或“请记住”的内容。由行为推断出的偏好或模式必须有多次独立且一致的证据；不得从一次行为、一次选择或角色自己的猜测推导长期事实。
- 以下内容不得写入：问候和普通闲聊；一次性动作、玩笑、调情、色情细节或剧情台词；某一刻的情绪、欲望、身体感受和临时想法；当前服饰、裸露、姿势、手持物、地点、环境和故事时刻；角色本轮如何回应；很快会失效的安排；无需记住也能由 Identity、Soul、World 或近期对话直接得出的内容。
- “今天吃了什么”“刚才做了什么”“这一次喜欢或拒绝了什么”“当前穿什么、在哪里、什么姿势”等鸡毛蒜皮的连续性由近期历史和 World 负责，不进入长期记忆。
- 人格自我认知、对用户的情感、说话语气、请求倾向和底线属于 Soul，不写入长期记忆。
- 当前活跃记忆默认保留；最近材料没有提到旧记忆，不代表旧记忆失效。
- 新内容与旧内容重复时使用 merge；事实后来变化时使用 revise，保留变化意义。
- 接近容量时合并重复和同一事件的细节；低价值细节只有 importance 不高于 2 且未保护时才可 archive。
- 重要承诺、明确要求记住的内容、关系里程碑和未完成安排应提高 importance；importance=5 自动保护。
- 不使用现实技术日期或时间，只保留对话明确出现的故事时间和故事先后。
- 不得为了显得完成了刷新而创建低价值记忆；无需调整时必须输出空 operations。

输出严格 JSON：
{{
  "operations": [
    {{
      "op": "add",
      "text": "新记忆",
      "section": "分类",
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
      "section": "分类",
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
