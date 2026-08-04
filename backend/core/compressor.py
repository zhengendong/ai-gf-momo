"""
上下文窗口管理模块
估算 token 数，触发压缩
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
    和前端"上下文窗口(K)"单位一致。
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
    system = """你是 MemoryAgent 的连续剧情压缩模块，不参与角色对话。
将即将离开完整上下文窗口的旧对话合并进已有摘要，供后续对话继续承接。
保留人物关系、事件因果、承诺与决定、情绪转折、明确的故事时间线、地点/场景变化，以及影响后续剧情的状态变化。
合并重复信息，按故事发生顺序写成紧凑摘要，不要逐句复述，不要写成流水账。
输入不包含可采信的现实系统时间；不得根据技术时间戳补写日期或时钟。
只输出更新后的摘要正文，不要标题、解释、JSON 或 Markdown 代码块。"""
    user = f"""已有的摘要：
{old_summary or "（无）"}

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
