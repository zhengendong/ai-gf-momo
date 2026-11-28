"""
Pydantic 数据模型
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class StreamChunk(BaseModel):
    """流式响应块（WebSocket）"""
    type: str = Field(
        ...,
        description=(
            "类型: text, reply, scene_divider, image, image_status, status_update, "
            "state_update, context_usage, context_progress, memory_updated, turn_stage, "
            "turn_revision_state, done"
        ),
    )
    content: Optional[str] = Field(None, description="文本内容")
    message: Optional[str] = Field(None, description="面向用户的简短状态或错误说明")
    url: Optional[str] = Field(None, description="图片 URL")
    character: Optional[str] = Field(None, description="角色 ID")
    done: bool = Field(False, description="是否结束")


class AgentOutput(BaseModel):
    """Immutable narrative reply and lightweight capability decisions."""
    reply: str = Field(..., description="角色回复正文")
    soul_candidate: Optional[str] = Field(
        None,
        description="主 Agent识别出的稳定关系、边界或内在立场变化候选；由后台 SoulAgent 二次审核",
    )
    image_intent: Optional[bool] = Field(
        None,
        description="生图开启时由 Momo 作出的交付决定",
    )



class ImageRegenerationResponse(BaseModel):
    """Response for regenerating an existing frozen image job."""
    image_url: str = Field(..., description="生成的图片 URL")
    prompt_used: str = Field(..., description="实际使用的提示词")
    generated_at: datetime = Field(default_factory=datetime.utcnow)


class CharacterProfile(BaseModel):
    """角色 profile"""
    name: str = Field(..., description="角色名称")
    avatar: str = Field(default="💕", description="头像 emoji")
    avatar_role: str = Field(..., description="视觉锚点角色")
    body_type: str = Field(..., description="体型标签")
    appearance: str = Field(..., description="外貌标签")


class AppSettings(BaseModel):
    """应用设置"""
    active_character: str = Field(default="momo")
    context: dict = Field(default_factory=lambda: {
        "history_turns_before_compression": 50,
        "history_turns_to_keep": 20,
    })
    comfyui: dict = Field(default_factory=dict)
    world_tracking: dict = Field(default_factory=lambda: {
        "enabled": True,
        "revision": 1,
    })
    memory: dict = Field(default_factory=lambda: {
        "retention_days": 30,
        "long_term_memory_enabled": False,
        "long_term_turns_per_refresh": 15,
        "long_term_max_tokens": 5000,
        "soul_turns_per_refresh": 15,
        "vector_memory_enabled": False,
        "vector_top_k": 5,
        "vector_max_distance": 0.55,
    })
