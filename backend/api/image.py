"""Image history, regeneration, and ComfyUI status endpoints.

New images are created only through Momo response -> World projection -> Image Director. This
module never accepts a free-form generation prompt and never constructs a new
World state.
"""

import json
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from ..config import settings
from ..models.schemas import ImageRegenerationResponse
from ..services.comfyui import comfyui_service
from ..services.generation_settings import load_generation_settings
from ..tools.image_tool import ImageTool

logger = logging.getLogger(__name__)
router = APIRouter()

_histories: dict[str, list[dict]] = {}


class ImageRegenerateRequest(BaseModel):
    """Replace one recorded image using its own frozen final prompt."""

    image_url: str
    character: str | None = None


def _history_path(character: str) -> Path:
    return settings.get_images_dir(character) / "_history.json"


def invalidate_history_cache(character: str) -> None:
    """Force the next history read to use the character's files."""
    _histories.pop(character, None)


def _load_history(character: str) -> list[dict]:
    if character in _histories:
        return _histories[character]
    path = _history_path(character)
    if path.exists():
        try:
            items = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            items = []
    else:
        items = []
    _histories[character] = items
    return items


def _save_history(character: str) -> None:
    path = _history_path(character)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_histories[character], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _add_history(
    prompt: str,
    image_url: str,
    image_path: str,
    character: str | None = None,
    metadata: dict | None = None,
) -> None:
    from ..core.characters import get_active

    selected = character or get_active()
    record = {"prompt": prompt, "image_url": image_url, "image_path": image_path}
    if metadata:
        record["generation"] = metadata
    _load_history(selected).append(record)
    _save_history(selected)


@router.post("/regenerate", response_model=ImageRegenerationResponse)
async def regenerate_image(request: ImageRegenerateRequest):
    """Regenerate one history entry without consulting mutable World state."""
    from ..core.characters import get_active
    from ..core.chat_history import replace_chat_image_url

    character = request.character or get_active()
    original_url = str(request.image_url or "").strip()
    items = _load_history(character)
    index = next(
        (idx for idx, item in enumerate(items) if item.get("image_url") == original_url),
        None,
    )
    if index is None:
        raise HTTPException(status_code=404, detail="未找到对应的图片历史记录")

    original = dict(items[index])
    prompt = str(original.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="该历史图片没有可复用的冻结提示词")

    try:
        if not await comfyui_service.check_status():
            raise HTTPException(status_code=503, detail="ComfyUI 服务不可用")

        profile = load_generation_settings()
        workflow = comfyui_service.build_workflow(
            prompt=prompt,
            negative_prompt=profile.negative_prompt,
            workflow_name=profile.workflow,
            workflow_dir=profile.workflow_dir,
            width=profile.width,
            height=profile.height,
            steps=profile.steps,
            cfg=profile.cfg,
            sampler=profile.sampler,
            scheduler=profile.scheduler,
            filename_prefix=character,
        )
        _, comfy_history = await comfyui_service.submit_and_wait(workflow)
        if not comfy_history:
            raise HTTPException(status_code=504, detail="图片生成超时")

        image_path = await ImageTool(comfyui_service).save_from_history(comfy_history, character)
        if not image_path:
            raise HTTPException(status_code=500, detail="ComfyUI 未返回可保存的最终图片")

        image_url = f"/static/{character}/images/{Path(image_path).name}"
        replacement = dict(original)
        replacement["image_url"] = image_url
        replacement["image_path"] = image_path
        metadata = dict(replacement.get("generation") or {})
        metadata["regenerated_from"] = original_url
        metadata["regeneration_count"] = int(metadata.get("regeneration_count") or 0) + 1
        replacement["generation"] = metadata

        replace_chat_image_url(character, original_url, image_url)
        items[index] = replacement
        _save_history(character)
        return ImageRegenerationResponse(image_url=image_url, prompt_used=prompt)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("图片重新生成失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"图片重新生成失败: {exc}") from exc


@router.get("/history")
async def get_generation_history(response: Response, limit: int = 10, character: str = None):
    from ..core.characters import get_active

    response.headers["Cache-Control"] = "no-store"
    items = _load_history(character or get_active())
    return {"total": len(items), "items": items[-limit:][::-1]}


@router.get("/status")
async def check_comfyui_status():
    return {
        "comfyui_available": await comfyui_service.check_status(),
        "comfyui_url": comfyui_service.base_url,
    }
