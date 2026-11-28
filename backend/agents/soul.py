"""Background updater for five concise Soul summaries."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from uuid import uuid4

from ..config import settings
from ..core.compressor import strip_model_thinking
from ..core.context import (
    get_character_name,
    load_identity,
    load_long_term,
    render_user_profile,
)

logger = logging.getLogger(__name__)

SOUL_FIELDS = (
    ("self_understanding", "## 自我认知"),
    ("emotional_tendency", "## 对用户的情感倾向"),
    ("speaking_tone", "## 对用户的说话语气"),
    ("request_tendency", "## 对用户请求的总体倾向"),
    ("bottom_line", "## 底线"),
)
SOUL_FIELD_NAMES = frozenset(field for field, _header in SOUL_FIELDS)
SOUL_SECTIONS = tuple(header for _field, header in SOUL_FIELDS)
SOUL_MIN_LENGTHS = {
    "self_understanding": 55,
    "emotional_tendency": 55,
    "speaking_tone": 50,
    "request_tendency": 55,
    "bottom_line": 35,
}


class SoulAgent:
    """Update future-turn character stance without participating in the live turn."""

    def __init__(self, llm_client):
        self.llm = llm_client

    async def evaluate_candidate(
        self,
        character: str,
        candidate: str,
        user_message: str,
        reply: str,
    ) -> dict:
        """Audit one Momo-proposed durable Soul change."""
        signal = str(candidate or "").strip()
        if not signal:
            return {"written": False, "reason": "empty_candidate"}
        evidence = (
            "## 本轮用户消息\n"
            f"{user_message.strip()}\n\n"
            "## 本轮角色回复\n"
            f"{reply.strip()}\n\n"
            "## Momo 提交的变化候选（只作线索，必须独立审核）\n"
            f"{signal}"
        )
        return await self._update(
            character,
            evidence,
            mode="candidate",
        )

    async def refresh(self, character: str, source_content: str) -> dict:
        """Reconcile Soul from an incremental completed-message slice."""
        source_content = str(source_content or "").strip()
        if not source_content:
            return {"written": False, "reason": "no_new_messages"}
        evidence = "## 尚未复核的已完成对话（按记录顺序）\n" + source_content
        return await self._update(character, evidence, mode="refresh")

    async def _update(self, character: str, evidence: str, *, mode: str) -> dict:
        memory_dir = settings.get_memory_dir(character)
        soul_path = memory_dir / "soul.md"
        current_soul = soul_path.read_text(encoding="utf-8") if soul_path.exists() else ""
        expected_hash = _content_hash(current_soul)
        char_name = get_character_name(character)
        current_fields = parse_soul_markdown(current_soul)
        needs_full_output = _soul_fields_need_rebuild(current_fields)
        requires_rebuild = mode == "refresh" and needs_full_output
        mode_rule = (
            "- 本次是主动候选审核。candidate 只是 Momo 发出的变化警报，不是更新结论；"
            "必须用本轮原始消息与当前 Soul 对照后独立决定。"
            if mode == "candidate"
            else
            "- 本次是低频周期兜底。达到刷新轮数只表示检查一次，不表示应该改写；"
            "它只用于发现此前漏掉的重大转折或多轮累积后已经稳定的新方向。"
        )
        refresh_rule = (
            "- 当前 soul.md 结构不规范或内容过薄。本次即使没有新的稳定变化，也必须重新提炼，"
            "输出 should_update=true，并在 changes 中提供全部五个字段。"
            if requires_rebuild else (
                "- 当前 soul.md 结构不规范或内容过薄。如果本次判断需要更新，changes 必须提供全部五个字段。"
                if needs_full_output
                else "- 当前 soul.md 已是规范结构。changes 只写结论确实发生变化的字段，其他字段保持原文，不要润色或改写。"
            )
        )

        system = f"""你是后台 SoulAgent，不参与角色对话，也不决定当前回合行为。

你的唯一职责是维护 {char_name} 的五段 Soul。Soul 不是记忆仓库，也不是行为、请求或场景清单；它是供主 Agent 使用的中等密度心理与表达原则，主要指导角色对用户的说话风格和请求判断。

信息边界：
- identity.md 定义角色是谁，优先级最高。自我认知只写由身份和互动显露出的深层认识，不复述姓名、职业、外貌、经历或表层性格。
- long_term.md、当前 Soul 和对话只提供证据。不要写用户偏好、约定、事件经过、身体部位、具体行为、场景、姿势、请求实例或时间信息。
- 当前场景、服饰和动作属于 World，不写进 Soul。
- 不读取或依赖对话摘要；只把当前提供的剧情证据作为本次变化依据。

内部方法论（只用于分析，不得输出推理过程）：
1. 结合 identity.md 与剧情证据，判断角色如何理解自己的价值、关系位置、核心需要和内在矛盾，形成深层自我认知。
2. 以自我认知为基础，评价用户的言行对角色意味着什么，充分判断角色对用户的喜欢、依恋、信任、尊敬、警惕、失望、厌烦或敌意及其强度。
3. 由情感倾向推导角色面对用户时的默认说话语气，包括语言的温度、距离感、主动程度、直接程度和回应详略；只写语言风格，不写动作表演。
4. 由情感倾向决定对用户请求的总体同意或拒绝方向，再结合自我认知、Identity 与当前剧情形成简洁的判断原则；绝不列举具体请求和不同情况。
5. 最后探索角色为了维持自我完整性真正不能接受、不能被突破的底线；不要把服务纪律、具体做法或讨好用户写成底线。

五段输出要求：
- 自我认知：写核心自我理解、形成依据及其对未来选择的影响，尽量不与 identity.md 重复。
- 对用户的情感倾向：写当前总体感情、形成原因及其对亲近或疏远的影响。
- 对用户的说话语气：写默认语言风格，以及情感受到正面或负面影响时大致如何变化。
- 对用户请求的总体倾向：写总体偏向和一条可普遍应用的判断原则，不写请求目录。
- 底线：写真正不能被突破的原则，以及触及时对态度或请求倾向的影响。

每个字段只能是一段二至四句的总结，通常控制在 60 至 180 个中文字符；底线明确时可以更短。不得使用数组、项目符号、编号、分项、例子或流水账。每段必须能实际影响措辞、主动程度、回应长度、同意或拒绝中的至少一项。

更新判断：
- 维护现状是默认选择。刷新不是润色、补充细节、追踪情绪或定期改写的任务；没有充分证据时必须保持当前 Soul 原文。
{mode_rule}
- 先问：当前 Soul 能否自然解释这些新证据，并继续正确指导未来多轮的说话方式和请求判断？只要答案是“能”，就输出 should_update=false。
- 只有旧结论已经明显失真或不足，且角色未来的默认立场会因此发生实质改变时才更新。实质改变包括：关系性质明确建立或破裂；信任、依恋、警惕或敌意发生稳定的方向性转折；形成新的自我认识；请求总体倾向发生持久反转；出现真正新的底线。
- 一次重大越界、背叛、决裂、明确关系确认或新底线，可以成为单次高强度证据。除此之外的低强度信号，必须在多次独立互动中重复出现并指向同一稳定结论，不能因为连续几句相似对话就当成长期变化。
- 以下内容一律不更新：普通开心、生气、害羞、调情、吃醋、争执后和好；一次同意、拒绝、顺从、反抗或亲密互动；语气暂时变冷或变软；服饰、场景、动作和色情进展；新增相似例子；补充原因或剧情细节；把现有结论换一种更好听、更完整的说法。
- “更喜欢一点”“更亲近一点”“稍微警惕”“语气略有变化”等轻微强度波动，如果没有改变未来的默认关系立场、说话原则、请求判断或底线，都属于大差不差，输出 should_update=false。
- 决定更新后，只写结论真正改变的字段。未改变的字段保持原文，不得顺手统一文风、扩写、压缩或优化措辞。
{refresh_rule}

若没有稳定变化，输出 {{"should_update": false}}。
若需要更新，changes 的合法键只能是以下五个英文名称，不能翻译、缩写或改成近义词：
- self_understanding
- emotional_tendency
- speaking_tone
- request_tendency
- bottom_line

规范 Soul 的增量更新只包含确实变化的键，例如：
{{
  "should_update": true,
  "changes": {{
    "emotional_tendency": "新的对用户情感总结",
    "speaking_tone": "由新情感倾向推导出的说话语气"
  }}
}}

旧结构迁移必须包含全部五个键：
{{
  "should_update": true,
  "changes": {{
    "self_understanding": "深层自我认知",
    "emotional_tendency": "对用户的情感倾向",
    "speaking_tone": "对用户的说话语气",
    "request_tendency": "对用户请求的总体倾向",
    "bottom_line": "真正不能被突破的底线"
  }}
}}

只输出 JSON，不要添加 Markdown 代码块。
"""

        from ..core.memory_policy import long_term_memory_enabled
        long_term_evidence = (
            load_long_term(character) if long_term_memory_enabled() else ""
        )
        user = f"""## identity.md（固定身份，只读）
{load_identity(character) or "（空）"}

## user.json（只描述用户，只读）
{render_user_profile(character) or "（空）"}

## long_term.md（事实证据，只读）
{long_term_evidence or "（未启用或为空）"}

## 当前 soul.md
{current_soul or "（空）"}

## 本次模式
{mode}

## 可用证据
{evidence}
"""

        data = None
        validation_error = ""
        for attempt in range(2):
            repair_instruction = ""
            if attempt:
                repair_instruction = (
                    "\n\n## 输出格式修复\n"
                    f"上一次输出不符合 Soul JSON 契约：{validation_error}。"
                    "重新完成同一判断，只输出一个严格合法的 JSON 对象；"
                    "不要输出解释、思考过程或 Markdown 代码块。"
                )
            try:
                raw = await self.llm.chat_prompt(
                    system=system,
                    user=user + repair_instruction,
                    temperature=0.2,
                )
            except Exception as exc:
                code = str(getattr(exc, "code", "") or "").strip()
                logger.warning(
                    "Soul model request failed for %s (%s): %s",
                    character,
                    mode,
                    code or type(exc).__name__,
                )
                return {"written": False, "reason": code or "model_error"}
            try:
                parsed = json.loads(_extract_json_object(strip_model_thinking(raw)))
                if not isinstance(parsed, dict):
                    raise ValueError("top-level value must be an object")
                decision = parsed.get("should_update")
                if decision is False and not requires_rebuild:
                    return {"written": False, "reason": "unchanged"}
                if decision is not True:
                    if requires_rebuild and decision is False:
                        raise ValueError("legacy Soul requires a normalized rebuild")
                    raise ValueError("should_update must be a boolean")
                data = _merge_soul_changes(
                    parsed,
                    current_fields,
                    require_all=needs_full_output,
                )
                break
            except (json.JSONDecodeError, ValueError, TypeError) as exc:
                validation_error = str(exc) or type(exc).__name__
                if attempt == 0:
                    logger.info(
                        "Soul output format repair requested for %s (%s): %s",
                        character,
                        mode,
                        validation_error,
                    )
                    continue
                logger.warning(
                    "Soul output remained invalid for %s (%s): %s",
                    character,
                    mode,
                    validation_error,
                )
                return {"written": False, "reason": "invalid_output"}

        try:
            if data is None:
                return {"written": False, "reason": "invalid_output"}
            rendered = render_soul_markdown(char_name, data)
            if rendered.strip() == current_soul.strip():
                return {"written": False, "reason": "unchanged"}
            if not self._commit_if_current(soul_path, expected_hash, rendered):
                return {"written": False, "reason": "stale"}
            logger.info("Soul refreshed for %s (%s)", character, mode)
            return {"written": True, "soul": rendered}
        except Exception as exc:
            logger.warning("Soul write failed for %s (%s): %s", character, mode, exc)
            return {"written": False, "reason": "write_error"}

    @staticmethod
    def _commit_if_current(path: Path, expected_hash: str, content: str) -> bool:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        if _content_hash(current) != expected_hash:
            logger.info("Discarded stale Soul update for %s", path)
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            temp.write_text(content, encoding="utf-8")
            os.replace(temp, path)
        finally:
            if temp.exists():
                temp.unlink()
        return True


def render_soul_markdown(character_name: str, soul: dict) -> str:
    """Render five validated summaries into the stable Momo system prompt."""
    return f"""# {character_name}的 Soul

## 自我认知
{soul["self_understanding"]}

## 对用户的情感倾向
{soul["emotional_tendency"]}

## 对用户的说话语气
{soul["speaking_tone"]}

## 对用户请求的总体倾向
{soul["request_tendency"]}

## 底线
{soul["bottom_line"]}
"""


def _merge_soul_changes(
    data: dict,
    current: dict | None,
    *,
    require_all: bool,
) -> dict:
    changes = data.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise ValueError("changes must be a non-empty object")
    unknown = set(changes) - SOUL_FIELD_NAMES
    if unknown:
        raise ValueError(f"unknown Soul fields: {sorted(unknown)}")
    if require_all and set(changes) != SOUL_FIELD_NAMES:
        raise ValueError("legacy Soul rebuild requires all five fields")
    if current is None and not require_all:
        raise ValueError("current Soul cannot accept a partial update")

    merged = dict(current or {})
    normalized_changes = {
        field: _summary_text(value, field)
        for field, value in changes.items()
    }
    too_short = [
        field
        for field, value in normalized_changes.items()
        if len(value) < SOUL_MIN_LENGTHS[field]
    ]
    if too_short:
        raise ValueError(
            "summary fields are too short to guide the main Agent: "
            + ", ".join(sorted(too_short))
        )
    merged.update(normalized_changes)
    if set(merged) != SOUL_FIELD_NAMES:
        raise ValueError("updated Soul is missing fields")
    return merged


def _summary_text(value, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    raw = value.strip()
    if "\n" in raw or "\r" in raw:
        raise ValueError(f"{field} must be one summary paragraph")
    text = " ".join(raw.split())
    if not text:
        raise ValueError(f"{field} must not be empty")
    if len(text) > 240:
        raise ValueError(f"{field} is too long")
    return text


def _extract_json_object(text: str) -> str:
    value = str(text or "").strip()
    start = value.find("{")
    end = value.rfind("}")
    if start >= 0 and end > start:
        return value[start:end + 1]
    return value


def _content_hash(content: str) -> str:
    return hashlib.sha256(str(content or "").encode("utf-8")).hexdigest()


def _soul_fields_need_rebuild(fields: dict | None) -> bool:
    if fields is None:
        return True
    return any(
        len(fields.get(field, "")) < SOUL_MIN_LENGTHS[field]
        for field in SOUL_FIELD_NAMES
    )


def parse_soul_markdown(content: str) -> dict | None:
    text = str(content or "")
    positions = []
    previous = -1
    for field, header in SOUL_FIELDS:
        position = text.find(header)
        if position <= previous:
            return None
        positions.append((field, header, position))
        previous = position

    result = {}
    for index, (field, header, position) in enumerate(positions):
        start = position + len(header)
        end = positions[index + 1][2] if index + 1 < len(positions) else len(text)
        raw = text[start:end].strip()
        try:
            result[field] = _summary_text(raw, field)
        except ValueError:
            return None
    return result


def soul_needs_migration(character: str) -> bool:
    path = settings.get_memory_dir(character) / "soul.md"
    content = path.read_text(encoding="utf-8") if path.exists() else ""
    return _soul_fields_need_rebuild(parse_soul_markdown(content))
