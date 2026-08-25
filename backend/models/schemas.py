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
            "state_update, context_usage, memory_updated, turn_stage, done"
        ),
    )
    content: Optional[str] = Field(None, description="文本内容")
    message: Optional[str] = Field(None, description="面向用户的简短状态或错误说明")
    url: Optional[str] = Field(None, description="图片 URL")
    character: Optional[str] = Field(None, description="角色 ID")
    done: bool = Field(False, description="是否结束")


class ImageIntent(BaseModel):
    """Momo's image delivery decision; never contains prompt semantics."""
    requested: bool = Field(..., description="本轮是否请求后台生成图片")
    reason: Optional[str] = Field(None, description="请求或跳过图片的简短语义原因")


class AgentOutput(BaseModel):
    """Immutable narrative reply and lightweight capability decisions."""
    action: str = Field(..., description="一个简洁的动作或状态描写")
    speech: Optional[str] = Field(..., description="一段自然台词；特殊无台词模式可为空")
    soul_candidate: Optional[str] = Field(
        None,
        description="主 Agent识别出的稳定关系、边界或内在立场变化候选；由后台 SoulAgent 二次审核",
    )
    image_intent: Optional[ImageIntent] = Field(
        None,
        description="生图开启时由 Momo 作出的交付决定；不包含镜头或提示词",
    )
    persist_context: bool = Field(True, description="是否写入上下文和记忆")

    @property
    def reply_text(self) -> str:
        """Compact labelled projection for memory, indexing and model context."""
        parts = [f"[动作] {self.action.strip()}"]
        if self.speech and self.speech.strip():
            parts.append(f"[台词] {self.speech.strip()}")
        return "\n".join(parts)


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
    context: dict = Field(default_factory=lambda: {"max_tokens": 16000, "compress_at": 0.85})
    comfyui: dict = Field(default_factory=dict)
    memory: dict = Field(default_factory=lambda: {
        "retention_days": 30,
        "long_term_turns_per_refresh": 15,
        "long_term_max_tokens": 5000,
        "soul_turns_per_refresh": 15,
        "vector_recall_enabled": True,
        "vector_top_k": 5,
        "vector_max_distance": 0.55,
    })
