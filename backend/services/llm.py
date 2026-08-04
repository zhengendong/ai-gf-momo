"""
LLM 服务模块
封装 OpenAI 兼容 API 调用（支持 Minimax / DeepSeek / OpenAI）
"""

import json
import logging
import re
from typing import Any, AsyncGenerator, Optional

import httpx

from ..config import settings
from .llm_compat import shape_tool_call_payload

logger = logging.getLogger(__name__)


def _without_hidden_reasoning(value):
    if isinstance(value, dict):
        return {
            key: _without_hidden_reasoning(item)
            for key, item in value.items()
            if "reasoning" not in str(key).lower()
            and "thinking" not in str(key).lower()
        }
    if isinstance(value, list):
        return [_without_hidden_reasoning(item) for item in value]
    return value


def visible_model_feedback(message) -> Any:
    """Keep observable assistant output for logs without exposing reasoning fields."""
    if not isinstance(message, dict):
        return message
    feedback = _without_hidden_reasoning({
        key: message.get(key)
        for key in ("role", "content", "tool_calls", "function_call", "refusal")
        if key in message
    })
    content = feedback.get("content")
    if isinstance(content, str):
        feedback["content"] = re.sub(
            r"<think>.*?(?:</think>|$)",
            "",
            content,
            flags=re.DOTALL | re.IGNORECASE,
        ).strip()
    return feedback


def _feedback_json(message) -> str:
    try:
        return json.dumps(visible_model_feedback(message), ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(visible_model_feedback(message))


class LLMServiceError(RuntimeError):
    """A safe, user-classifiable failure from an upstream chat provider."""

    def __init__(self, code: str, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


POLICY_MARKERS = (
    "content_filter", "content filter", "content policy", "safety policy",
    "moderation", "safety", "unsafe", "policy violation", "violat",
    "内容审核", "内容安全", "安全策略", "内容策略", "违规", "敏感内容",
    "无法协助生成", "无法提供色情", "无法提供露骨",
)

CONTEXT_MARKERS = (
    "context length", "context window", "maximum context", "too many tokens",
    "max tokens", "token limit", "上下文长度", "上下文窗口",
)


def is_content_policy_block(text: str) -> bool:
    """Recognize provider safety rejections without exposing their raw body."""
    normalized = str(text or "").lower()
    return any(marker in normalized for marker in POLICY_MARKERS)


def classify_http_failure(status_code: int, body: str) -> str:
    """Map an OpenAI-compatible HTTP failure to a stable public error code."""
    if is_content_policy_block(body):
        return "content_blocked"
    if any(marker in str(body or "").lower() for marker in CONTEXT_MARKERS):
        return "context_rejected"
    if status_code in {401, 403}:
        return "authentication_failed"
    if status_code == 429:
        return "rate_limited"
    if status_code in {408, 504}:
        return "request_timed_out"
    if 500 <= status_code <= 599:
        return "provider_unavailable"
    if status_code in {400, 413, 422}:
        return "request_rejected"
    return "provider_error"


class LLMService:
    """LLM 服务"""

    def __init__(self):
        self.api_key = ""
        self.model = ""
        self.base_url = ""
        self.temperature = 0.8
        self.max_tokens = 2048
        self.profile: dict = {}
        self._client: Optional[httpx.AsyncClient] = None
        self.reload_from_profile()

    def reload_from_profile(self):
        """从 llm_profiles.json 重新加载当前激活的配置"""
        try:
            from .llm_profiles import get_active_profile
            profile = get_active_profile()
            self.profile = dict(profile)
            self.api_key = profile.get("api_key", "")
            self.model = profile.get("model", "")
            self.base_url = profile.get("base_url", "")
            self.temperature = profile.get("temperature", 0.8)
            self.max_tokens = profile.get("max_tokens", 2048)
            self._client = None
            logger.info(f"LLMService 已加载: {profile.get('name')} model={self.model} url={self.base_url}")
        except Exception as e:
            logger.error(f"加载 profile 失败: {e}", exc_info=True)
            self.api_key = settings.llm.api_key
            self.model = settings.llm.model
            self.base_url = settings.llm.base_url
            self.temperature = settings.llm.temperature
            self.max_tokens = settings.llm.max_tokens
            self.profile = {
                "provider": "custom",
                "model": self.model,
                "base_url": self.base_url,
            }
            logger.info(f"LLMService 回退 env: model={self.model} url={self.base_url}")
    
    async def _get_client(self) -> httpx.AsyncClient:
        """获取 HTTP 客户端"""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json"
                },
                timeout=120.0
            )
        return self._client
    
    async def chat_prompt(
        self,
        system: str,
        user: str,
        temperature: float = None,
        max_tokens: int = None
    ) -> str:
        """使用 system + user 字符串的便捷聊天接口"""
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        return await self.chat(messages, temperature, max_tokens)

    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = None,
        max_tokens: int = None
    ) -> str:
        """聊天补全（非流式）"""
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
        }
        message = await self._request_completion(payload)
        content = message.get("content")
        if content is None:
            return ""
        if not isinstance(content, str):
            raise LLMServiceError("provider_response_invalid", "upstream LLM content is malformed")
        return content

    async def tool_call(
        self,
        *,
        messages: list[dict],
        tools: list[dict],
        temperature: float = None,
        max_tokens: int = None,
    ) -> dict:
        """Request one native tool call using the complete current-turn chain."""
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
            "tools": tools,
        }
        return await self._request_completion(shape_tool_call_payload(payload, self.profile))

    async def _request_completion(self, payload: dict) -> dict:
        """Send one OpenAI-compatible completion request and return its message."""
        client = await self._get_client()
        try:
            response = await client.post("/chat/completions", json=payload)
            response.raise_for_status()

            data = response.json()
            choice = data["choices"][0]
            message = choice["message"]
            logger.info(
                "LLM 模型返回: model=%s mode=%s finish_reason=%s message=%s",
                self.model,
                "tool_call" if payload.get("tools") else "text",
                choice.get("finish_reason"),
                _feedback_json(message),
            )
            if not isinstance(message, dict):
                raise TypeError("completion message must be an object")
            logger.info(f"LLM 聊天完成: model={self.model}")
            return message

        except httpx.HTTPStatusError as e:
            body = e.response.text[:500]
            logger.error(f"LLM API {e.response.status_code}: {body}")
            if e.response.status_code == 422:
                from ..core.compressor import estimate_tokens
                prompt_text = json.dumps(payload, ensure_ascii=False)
                logger.error(f"422 请求大小: {len(prompt_text)} 字符 ~{estimate_tokens(prompt_text)} tokens")
            raise LLMServiceError(
                classify_http_failure(e.response.status_code, body),
                f"upstream LLM HTTP {e.response.status_code}",
                status_code=e.response.status_code,
            ) from e
        except httpx.TimeoutException as e:
            logger.error(f"LLM 请求超时: {e}")
            raise LLMServiceError("request_timed_out", "upstream LLM request timed out") from e
        except httpx.RequestError as e:
            logger.error(f"LLM 网络请求失败: {e}")
            raise LLMServiceError("connection_failed", "upstream LLM connection failed") from e
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
            logger.error(f"LLM 响应结构异常: {e}")
            raise LLMServiceError("provider_response_invalid", "upstream LLM response is malformed") from e
        except Exception as e:
            logger.error(f"LLM 调用失败: {e}")
            raise
    
    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float = None,
        max_tokens: int = None
    ) -> AsyncGenerator[str, None]:
        """聊天补全（流式）- 带自动降级到非流式"""
        client = await self._get_client()
        
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature or self.temperature,
            "max_tokens": max_tokens or self.max_tokens,
            "stream": True
        }
        
        try:
            async with client.stream("POST", "/chat/completions", json=payload) as response:
                response.raise_for_status()
                
                buffer = ""
                async for chunk in response.aiter_text():
                    buffer += chunk
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        line = line.strip()
                        
                        if not line:
                            continue
                        
                        if line.startswith("data: "):
                            data_str = line[6:]
                            
                            if data_str == "[DONE]":
                                return
                            
                            try:
                                data = json.loads(data_str)
                                choices = data.get("choices", [])
                                if choices:
                                    delta = choices[0].get("delta", {})
                                    content = delta.get("content", "")
                                    if content:
                                        yield content
                            except json.JSONDecodeError:
                                continue
            
            logger.info(f"LLM 流式聊天完成: model={self.model}")
            
        except httpx.HTTPStatusError as e:
            logger.warning(f"流式请求失败，降级到非流式: {e.response.status_code}")
            content = await self.chat(messages, temperature, max_tokens)
            yield content
        except Exception as e:
            logger.warning(f"流式请求异常，降级到非流式: {e}")
            content = await self.chat(messages, temperature, max_tokens)
            yield content
    
    async def close(self):
        """关闭客户端"""
        if self._client and not self._client.is_closed:
            await self._client.aclose()


# 全局 LLM 服务实例
llm_service = LLMService()
