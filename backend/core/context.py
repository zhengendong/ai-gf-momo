"""
上下文组装模块
从多角色目录读取文件，拼成 Momo Agent 的 user prompt
"""

import json
import os
from pathlib import Path
from typing import Optional

from ..config import settings
from ..utils.helpers import read_markdown


def load_character_profile(character: str) -> dict:
    """加载角色 profile.json"""
    path = settings.get_character_dir(character) / "profile.json"
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def get_character_name(character: str) -> str:
    """Return the display name for a character id."""
    profile = load_character_profile(character)
    return profile.get("name") or character


def load_user_profile(character: str) -> dict:
    """Load the per-character user profile."""
    from .memory_v3 import load_user_profile as _load_user_profile
    return _load_user_profile(character)


def get_user_pet_name(character: str) -> str:
    """Return the name this character should use for the user."""
    profile = load_user_profile(character)
    return profile.get("user_pet_name") or "用户"


def render_user_profile(character: str) -> str:
    """Render user.json into prompt text for this character."""
    from .memory_v3 import render_user_profile as _render_user_profile
    return _render_user_profile(load_user_profile(character))


def load_identity(character: str) -> str:
    """加载角色 identity.md"""
    path = settings.get_character_dir(character) / "identity.md"
    if path.exists():
        return read_markdown(path)
    return ""


def load_soul(character: str) -> str:
    """加载角色 soul.md"""
    path = settings.get_memory_dir(character) / "soul.md"
    if path.exists():
        return read_markdown(path)
    return ""


def load_long_term(character: str) -> str:
    """加载角色 long_term.md"""
    path = settings.get_memory_dir(character) / "long_term.md"
    if path.exists():
        return read_markdown(path)
    return ""


def load_status(character: str) -> str:
    """加载角色 status.md"""
    from .state import read_status
    return read_status(character)


def load_conversation_summary(character: str) -> str:
    """加载对话摘要（如有）"""
    path = settings.get_memory_dir(character) / "conversation_summary.md"
    if path.exists():
        return read_markdown(path)
    return ""


def save_conversation_summary(character: str, summary: str):
    """Atomically project the current conversation summary to Markdown."""
    path = settings.get_memory_dir(character) / "conversation_summary.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(summary, encoding="utf-8")
    os.replace(temp, path)


def assemble_momo_prompt(
    character: str,
    user_message: str,
    chat_history: str = "",
    conversation_summary: str = "",
    recalled_memories: str = "",
    interaction_mode: str = "chat",
    scene_world_established: bool = False,
    world_available: bool = True,
    world_establishment_required: bool = True,
) -> str:
    """
    组装 Momo Agent 的 user prompt

    system prompt 已包含：agent.md + identity.md + soul.md。
    long_term.md 与其他每轮上下文在这里装配。

    Args:
        character: 角色名
        user_message: 用户消息
        chat_history: 最近 N 轮对话
        conversation_summary: 超出窗口的旧对话摘要
        recalled_memories: 用户需要查找细节时从向量库召回的历史片段
    """
    status = load_status(character) if world_available else ""
    from .memory_policy import long_term_memory_enabled
    long_term = load_long_term(character) if long_term_memory_enabled() else ""
    # Read the user profile once; rendering and the preferred form of address
    # both come from the same object.
    from .memory_v3 import load_user_profile as _load_user_profile
    from .memory_v3 import render_user_profile as _render_user_profile
    profile = _load_user_profile(character)
    # Gender is stated once in the participant facts below.
    user_profile = _render_user_profile({**profile, "gender": ""})
    user_pet_name = profile.get("user_pet_name") or "用户"
    character_profile = load_character_profile(character)
    character_gender = str(character_profile.get("gender") or "").strip()

    # `status.md` is the readable projection while the snapshot is the
    # structured initialization flag. Avoid calling is_state_initialized(),
    # which would read both files again on every prompt assembly.
    parts = [
        "# 当前上下文包",
        "",
        "## 0. 参与者事实",
        f"- 角色性别：{character_gender or '未设置'}",
        f"- 玩家性别：{profile.get('gender') or '未设置'}",
        "",
        "## 1. user.json（用户信息）",
        user_profile or "（未填写）",
    ]
    initialized = False
    if world_available:
        from .state import read_state_snapshot
        state_snapshot = read_state_snapshot(character)
        initialized = state_snapshot.get("initialized")
        if initialized is None:
            initialized = "未构建" not in status
        status_explanation = (
            "以下状态是 World 已提交的客观事实。它不是猜测、建议或可选参考；"
            "服饰和场景事实不得被历史对话、记忆或角色惯性否认。"
            if initialized
            else "当前视觉状态尚未构建，穿着和场景中的“未构建”不表示裸体、空场景或任何既成事实。"
            "本轮初始场景任务必须明确建立故事时间、地点和角色实际穿着。"
        )
        parts.extend([
            "",
            "## 2. status.md（本轮开始时的客观视觉事实）",
            status_explanation,
            status or "（未填写）",
        ])
        from .world import inspect_world
        world_observation = inspect_world(character)
        parts.extend([
            "",
            "## 2.1 World Observation（工具可操作的结构化事实）",
            json.dumps(world_observation, ensure_ascii=False, indent=2),
        ])

    if long_term:
        parts.extend([
            "",
            "## 3. long_term.md（稳定长期记忆参考）",
            "长期记忆帮助延续关系与经历；若与 identity 或当前 World 冲突，以 identity 和 World 为准。",
            long_term,
        ])

    # 对话摘要（压缩后的旧对话）
    if conversation_summary:
        parts.append("## 4. 历史对话摘要（conversation_summary.md）")
        parts.append(conversation_summary)

    # 最近对话历史
    if chat_history:
        parts.append("## 5. 最近对话（chat_history）")
        parts.append(chat_history)

    if recalled_memories:
        parts.append("## 6. 向量召回（vector_recall，相关历史记录）")
        parts.append("以下是检索到的与当前话题相关的过往对话记录。")
        parts.append(recalled_memories)

    # 用户消息
    if world_available and initialized:
        parts.append("## 当前视觉事实约束")
        if (
            interaction_mode.startswith("initial_scene")
            or interaction_mode == "scene_transition"
        ) and scene_world_established:
            parts.append(
                "本次开场或转场的 World 已预先提交。必须以 World Observation 为唯一舞台事实生成动作和台词；"
                "不得在回复中再次改变地点、时间或穿着。"
            )
        elif interaction_mode == "scene_transition":
            parts.append(
                "当前 World 是转场前的权威起点。请通过本阶段注册的 World 工具建立下一幕已经成立的客观舞台。"
            )
        else:
            parts.append(
                "决策前必须以 World Observation 为本轮起点。若历史与 World 冲突，以 World 为准；"
                "本轮确实完成的持久变化必须在 action 中明确表达，回复发布后再通过 World 能力对账。"
            )
    if interaction_mode.startswith("initial_scene"):
        parts.append("## 7. 当前交互：构建初始场景")
        parts.append("这是界面或首条消息触发的故事初始化任务，不是用户角色说出的系统指令。")
        parts.append(user_message)
    elif interaction_mode == "scene_transition":
        parts.append("## 7. 当前交互：构建下一幕")
        parts.append("这是界面触发的剧情推进任务，不是用户角色说出的台词。")
        parts.append(user_message)
    else:
        parts.append("## 7. 当前用户消息")
        parts.append(f"{user_pet_name}说：{user_message}")
    parts.append("")
    if world_establishment_required and (
        interaction_mode.startswith("initial_scene")
        or interaction_mode == "scene_transition"
    ) and not scene_world_established:
        parts.append("请先依据完整上下文建立这一幕的 World，并调用 world_project。")
    else:
        parts.append("请依据完整上下文完成本轮角色回应，并调用 reply_publish。")

    return "\n\n".join(parts)


def append_daily_memory(character: str, content: str):
    """追加每日对话记录"""
    from datetime import date
    today = date.today().isoformat()
    path = settings.get_memory_dir(character) / f"{today}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(content + "\n\n")
