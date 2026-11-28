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


def retract_turn_images(character: str, turn_id: str) -> list[tuple[int, dict]]:
    """Hide image-history records owned by one retracted dialogue turn."""
    target = str(turn_id or "").strip()
    if not target:
        return []
    items = _load_history(character)
    removed = [
        (index, dict(item))
        for index, item in enumerate(items)
        if str((item.get("generation") or {}).get("turn_id") or "") == target
    ]
    if removed:
        _histories[character] = [
            item for item in items
            if str((item.get("generation") or {}).get("turn_id") or "") != target
        ]
        _save_history(character)
    return removed


def reinstate_turn_images(character: str, removed: list[tuple[int, dict]]) -> None:
    """Restore hidden image records after a failed reply regeneration."""
    if not removed:
        return
    items = list(_load_history(character))
    for index, record in sorted(removed, key=lambda item: item[0]):
        items.insert(min(max(0, int(index)), len(items)), dict(record))
    _histories[character] = items
    _save_history(character)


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
async def get_generation_history(
    response: Response,
    limit: int = 10,
    character: str = None,
    page: int | None = None,
    page_size: int = 12,
):
    from ..core.characters import get_active

    response.headers["Cache-Control"] = "no-store"
    items = _load_history(character or get_active())
    if page is not None:
        total = len(items)
        safe_page_size = max(1, min(page_size, 100))
        total_pages = max(1, (total + safe_page_size - 1) // safe_page_size)
        safe_page = min(max(1, page), total_pages)
        start = (safe_page - 1) * safe_page_size
        end = total - start
        begin = max(0, end - safe_page_size)
        page_items = items[begin:end][::-1]
        return {
            "total": total,
            "page": safe_page,
            "page_size": safe_page_size,
            "pages": total_pages,
            "items": page_items,
        }
    return {"total": len(items), "items": items[-limit:][::-1]}


@router.get("/status")
async def check_comfyui_status():
    return {
        "comfyui_available": await comfyui_service.check_status(),
        "comfyui_url": comfyui_service.base_url,
    }
