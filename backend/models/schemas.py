"""
Pydantic 数据模型
"""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class StreamChunk(BaseModel):
    """流式响应块（WebSocket）"""
    type: str = Field(
        ...,
        description=(
            "类型: text, scene_divider, image, image_status, status_update, "
            "state_update, context_usage, memory_updated, done"
        ),
    )
    content: Optional[str] = Field(None, description="文本内容")
    url: Optional[str] = Field(None, description="图片 URL")
    character: Optional[str] = Field(None, description="角色 ID")
    done: bool = Field(False, description="是否结束")


class AgentOutput(BaseModel):
    """Character agent output."""
    reply: str = Field(..., description="角色的对话回复")
    soul_candidate: Optional[str] = Field(
        None,
        description="主 Agent识别出的稳定关系、边界或内在立场变化候选；由后台 SoulAgent 二次审核",
    )
    persist_context: bool = Field(True, description="是否写入上下文和记忆")


class AgentToolCall(BaseModel):
    """One bounded action selected by the controlling Momo Agent."""
    tool: str = Field(..., description="工具名称")
    arguments: dict[str, Any] = Field(default_factory=dict, description="工具参数")
    call_id: str = Field(..., description="供应商原生工具调用 ID")


class AgentStep(BaseModel):
    """One ReAct iteration; the runtime executes the call and feeds back observation."""
    tool_call: AgentToolCall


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
