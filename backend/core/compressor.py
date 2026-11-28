"""
对话摘要与 token 粗略估算工具。

自动摘要由运行时按已完成对话轮数触发；token 估算只服务模型请求
安全上限和输出预算。
"""

import logging
import re

logger = logging.getLogger(__name__)


def strip_model_thinking(text: str) -> str:
    """Remove provider reasoning blocks before persisting summaries or replies."""
    if not text:
        return ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def estimate_tokens(text: str) -> int:
    """
    估算文本 token 数。
    中文约 1.5 字符/token，英文约 4 字符/token
    结果仅用于内部请求预算与前端估算展示。
    """
    if not text:
        return 0
    chinese = sum(1 for c in text if "\u4e00" <= c <= "\u9fff" or "\u3400" <= c <= "\u4dbf")
    others = len(text) - chinese
    return int(chinese * 1.5 + others * 0.3)


async def compress_conversation(
    llm_client,
    old_summary: str,
    turns_to_compress: str,
    max_summary_tokens: int,
    long_term: str = "",
    world_available: bool = True,
) -> str:
    """
    压缩旧对话为摘要

    Args:
        llm_client: LLM 客户端
        old_summary: 已有的摘要
        turns_to_compress: 需要压缩的对话轮次
        max_summary_tokens: 更新后摘要的最大输出 token

    Returns:
        新的摘要
    """
    world_rule = (
        "当前有独立 World 保存服饰、地点和环境；这些视觉状态不要在摘要中重复。"
        if world_available
        else "当前没有独立 World 提供连续性；摘要边界状态必须保留继续剧情所需的故事时间、地点、显著穿着和仍在延续的场面状态。"
    )
    system = f"""你是连续剧情的事实压缩器，不参与角色对话。你的产物是给后续对话使用的剧情交接记录，不是另一份长期记忆，也不是文学复述。

将即将离开完整上下文窗口的旧对话合并进已有摘要。判断每条信息是否保留时，只问：删除它以后，阅读“摘要＋最近完整对话”的模型是否可能误解剧情因果、人物认知或未完成事项？不会造成误解的信息应删除。

信息优先级：
1. 后文纠正后的有效事实、关键认知、重要承诺、边界和未完成事项。
2. 改变后续剧情走向或关系理解的关键事件，以及必要的原因、结果和发生顺序。
3. 角色与用户分别知道、误解或尚不知道的重要信息。
4. 被压缩片段结束时仍在延续的目标、冲突、关系气氛和剧情阶段。

必须丢弃：普通寒暄、重复台词和修辞、不影响后续的小动作、大段氛围或感官描写、没有新发展的重复情节、已经结束且没有后果的小插曲，以及被后文纠正的错误答案。{world_rule}不要为了完整而写流水账，不得补充输入中没有的推断。

输出固定使用以下四个 Markdown 二级栏目；没有内容的栏目写“（无）”：
## 已发生的关键剧情
按故事发生顺序记录关键事件及其因果结果。
## 关键认知与信息
记录谁知道什么、重要误解如何被纠正，以及会影响后续理解的信息。
## 未完成事项
记录尚未兑现的承诺、仍在延续的冲突、问题、目标和剧情线索。
## 摘要边界状态
记录截至本摘要覆盖范围结束时的剧情阶段、关系气氛和仍在延续的局面；这是旧片段的交接点，不冒充当前 World。

如果提供了 long_term.md，其中已经完整记录的稳定结论不要在摘要中孤立重复；只有它构成某个关键事件的必要因果时才简短引用。Long-term 未启用或为空时，摘要仍须独立保留剧情连续性所需事实。

滚动更新时要删除旧摘要中已经失效、被纠正或不再影响后续的内容，并合并重复信息。
输入不包含可采信的现实系统时间；不得根据技术时间戳补写日期或时钟。
只输出包含上述四个二级栏目的更新后完整摘要，不要额外总标题、解释、JSON 或 Markdown 代码块。"""
    user = f"""已有的摘要：
{old_summary or "（无）"}

当前 long_term.md（只用于去重，不得修改）：
{long_term or "（未启用或为空）"}

需要压缩的新对话：
{turns_to_compress}

请把更新后的完整摘要控制在 {max_summary_tokens} tokens 以内，并输出紧凑剧情摘要："""

    try:
        response = await llm_client.chat_prompt(
            system=system,
            user=user,
            max_tokens=max_summary_tokens,
        )
        return strip_model_thinking(response)
    except Exception as e:
        logger.error(f"压缩对话失败: {e}")
        return old_summary
