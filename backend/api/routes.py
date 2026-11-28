"""REST API routes for settings, characters, memory, and chat history."""

import json
import logging
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, StrictBool

from ..config import settings
from ..core.characters import (
    create_character,
    delete_character,
    get_active,
    get_profile,
    list_characters,
    switch_character,
    update_profile,
)
from ..core.skin_mapping import search_skin_mappings
from ..core.memory_policy import normalize_context_settings, normalize_memory_settings
from ..services.generation_settings import (
    load_generation_settings,
    normalize_image_generation_settings,
)
from ..services.world_tracking import (
    normalize_world_tracking_settings,
    prepare_world_tracking_update,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def _invalidate_character_runtime_caches(name: str) -> None:
    """Keep process-local views aligned with record-reset filesystem changes."""
    from ..api.image import invalidate_history_cache
    from ..api.ws import runtime

    invalidate_history_cache(name)
    runtime.clear_character_cache(name)


class ImageGenerationUpdate(BaseModel):
    """The global capability policy must not accept coercible UI values."""

    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class WorldTrackingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class SettingsUpdate(BaseModel):
    active_character: str = None
    context: dict = None
    comfyui: dict = None
    image_generation: ImageGenerationUpdate | None = None
    world_tracking: WorldTrackingUpdate | None = None
    memory: dict = None


@router.get("/settings")
async def get_settings():
    path = settings.settings_file
    if path.exists():
        current = json.loads(path.read_text(encoding="utf-8"))
        current.pop("heartbeat", None)
        current["context"] = normalize_context_settings(current.get("context"))
        if "memory" in current:
            current["memory"] = normalize_memory_settings(current.get("memory"))
        current["image_generation"] = normalize_image_generation_settings(
            current.get("image_generation")
        )
        current["world_tracking"] = normalize_world_tracking_settings(
            current.get("world_tracking")
        )
        return current
    return {
        "context": normalize_context_settings(None),
        "image_generation": normalize_image_generation_settings(None),
        "world_tracking": normalize_world_tracking_settings(None),
    }


@router.put("/settings")
async def update_settings(updates: SettingsUpdate):
    path = settings.settings_file
    current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    current.pop("heartbeat", None)
    if "memory" in current:
        current["memory"] = normalize_memory_settings(current.get("memory"))
    previous_vector_enabled = normalize_memory_settings(current.get("memory")).get(
        "vector_memory_enabled", False
    )
    for key, val in updates.model_dump(exclude_none=True).items():
        if val is not None:
            if key == "context":
                merged_context = {**dict(current.get("context") or {}), **val}
                try:
                    val = normalize_context_settings(merged_context, strict=True)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
            elif key == "memory":
                val = normalize_memory_settings({
                    **dict(current.get("memory") or {}),
                    **val,
                })
            elif key == "image_generation":
                val = normalize_image_generation_settings(val)
            elif key == "world_tracking":
                val = prepare_world_tracking_update(
                    current.get("world_tracking"),
                    bool(val.get("enabled")),
                )
            current[key] = val
    current["image_generation"] = normalize_image_generation_settings(
        current.get("image_generation")
    )
    current["world_tracking"] = normalize_world_tracking_settings(
        current.get("world_tracking")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f".{path.name}.tmp")
    temporary_path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary_path.replace(path)
    current_vector_enabled = normalize_memory_settings(current.get("memory")).get(
        "vector_memory_enabled", False
    )
    if previous_vector_enabled and not current_vector_enabled:
        from ..core.memory_policy import clear_vector_store_cache

        clear_vector_store_cache()
    return current


@router.get("/settings/comfyui/workflows")
async def list_comfyui_workflows(root_dir: str | None = None):
    """List JSON workflows from the configured ComfyUI user workflow folder."""
    selected_root = str(root_dir or "").strip()
    root = Path(selected_root) if selected_root else load_generation_settings().root_dir
    workflow_dir = root / "ComfyUI" / "user" / "default" / "workflows"
    try:
        workflows = sorted(
            path.name
            for path in workflow_dir.iterdir()
            if path.is_file() and path.suffix.lower() == ".json"
        )
    except OSError:
        workflows = []
    return {"workflows": workflows}


class ProfileUpdate(BaseModel):
    name: str = None
    gender: str = None
    avatar: str = None
    avatar_role: str = None
    body_type: str = None
    appearance: str = None
    visual_anchor: dict = None
    initial_scene: dict = None


class CreateCharacterRequest(BaseModel):
    name: str
    display_name: str = None
    gender: str = ""
    avatar: str = "💕"
    avatar_role: str = ""
    body_type: str = ""
    appearance: str = ""
    visual_anchor: dict = None
    identity: str = ""
    user_profile: dict = None
    initial_scene: dict = None


@router.get("/skin-mapping/search")
async def search_skin_mapping(q: str = "", limit: int = 20):
    return {"results": search_skin_mappings(q, limit=limit)}


@router.get("/characters")
async def get_characters():
    return {"characters": list_characters(), "active": get_active()}


@router.post("/characters/switch")
async def switch_char(name: str):
    try:
        switch_character(name)
        return {"status": "ok", "active": name}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/characters/create")
async def create_char(request: CreateCharacterRequest):
    try:
        visual_anchor = request.visual_anchor or {
            "role_tags": request.avatar_role,
            "body_tags": request.body_type,
            "appearance_tags": request.appearance,
        }
        # 视觉锚点只落 visual_anchor；角色性别作为参与者事实保留在 profile.json 顶层。
        create_character(request.name, {
            "name": request.display_name or request.name,
            "gender": request.gender,
            "avatar": request.avatar,
            "visual_anchor": visual_anchor,
            "identity": request.identity,
            "user_profile": request.user_profile,
            "initial_scene": request.initial_scene or {},
        })
        return {"status": "ok", "name": request.name}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.delete("/characters/{name}")
async def delete_char(name: str):
    try:
        delete_character(name)
        return {"status": "ok"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("删除角色失败: %s: %s", name, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"删除角色失败: {e}")


@router.delete("/characters/{name}/records")
async def clear_char_records(name: str):
    try:
        _invalidate_character_runtime_caches(name)
        from ..api.ws import runtime
        await runtime.reset_character_records(name)
        return {"status": "ok"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("清除角色记录失败 [%s]: %s", name, e, exc_info=True)
        raise HTTPException(status_code=500, detail="清除记录失败，请重试。") from e
    finally:
        _invalidate_character_runtime_caches(name)


@router.get("/characters/{name}/profile")
async def get_char_profile(name: str):
    try:
        return get_profile(name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.put("/characters/{name}/profile")
async def update_char_profile(name: str, updates: ProfileUpdate):
    try:
        update_profile(name, updates.model_dump(exclude_none=True))
        from ..api.ws import runtime
        runtime.reload_system_prompt(name)
        return {"status": "ok", "profile": get_profile(name)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/characters/{name}/identity")
async def get_char_identity(name: str):
    path = settings.get_character_dir(name) / "identity.md"
    if not path.exists():
        raise HTTPException(status_code=404, detail="identity.md 不存在")
    return {"content": path.read_text(encoding="utf-8")}


class TextUpdate(BaseModel):
    content: str


@router.put("/characters/{name}/identity")
async def update_char_identity(name: str, body: TextUpdate):
    try:
        get_profile(name)
        path = settings.get_character_dir(name) / "identity.md"
        path.write_text(body.content, encoding="utf-8")
        from ..api.ws import runtime
        runtime.reload_system_prompt(name)
        return {"status": "ok"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/characters/{name}/chat-history")
async def get_char_chat_history(name: str, limit: int = 500):
    try:
        from ..core.chat_history import chat_display_message, read_chat_history
        from ..core.turn_revisions import latest_turn_revision_state
        return {
            "messages": [chat_display_message(message) for message in read_chat_history(name, limit=limit)],
            "latest_revision": latest_turn_revision_state(name),
        }
    except Exception as e:
        logger.error("读取聊天记录失败: %s", e)
        return {"messages": [], "latest_revision": None}


class UserProfileUpdate(BaseModel):
    gender: str = None
    user_pet_name: str = None
    identity: str = None
    communication_style: str = None
    notes: str = None


@router.get("/characters/{name}/user-profile")
async def get_char_user_profile(name: str):
    from ..core.memory_v3 import load_user_profile
    return load_user_profile(name)


@router.put("/characters/{name}/user-profile")
async def update_char_user_profile(name: str, body: UserProfileUpdate):
    from ..core.memory_v3 import save_user_profile
    return save_user_profile(name, body.model_dump(exclude_none=True))


@router.get("/characters/{name}/long-term")
async def get_char_long_term(name: str):
    path = settings.get_memory_dir(name) / "long_term.md"
    if not path.exists():
        return {"content": ""}
    return {"content": path.read_text(encoding="utf-8")}


@router.put("/characters/{name}/long-term")
async def update_char_long_term(name: str, body: TextUpdate):
    from ..core.long_term_memory import save_manual_long_term
    from ..core.turn_revisions import mark_manual_memory_edit

    save_manual_long_term(name, body.content)
    mark_manual_memory_edit(name)
    return {"status": "ok"}


@router.get("/characters/{name}/soul")
async def get_char_soul(name: str):
    path = settings.get_memory_dir(name) / "soul.md"
    if not path.exists():
        return {"content": ""}
    return {"content": path.read_text(encoding="utf-8")}


@router.put("/characters/{name}/soul")
async def update_char_soul(name: str, body: TextUpdate):
    path = settings.get_memory_dir(name) / "soul.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body.content, encoding="utf-8")
    from ..core.turn_revisions import mark_manual_memory_edit
    mark_manual_memory_edit(name)
    from ..api.ws import runtime
    runtime.reload_system_prompt(name)
    return {"status": "ok"}


@router.post("/memory/condense")
async def trigger_condensation(character: str = None, target: str = "all"):
    char = character or get_active()
    normalized = "long_term" if target in ("memory", "long-term", "longterm") else target
    from ..api.ws import runtime

    result = await runtime._condense_memory(
        char,
        trigger="manual_api",
        target=normalized,
    )
    has_update = bool(
        isinstance(result, dict)
        and ((result.get("soul") or "").strip() or (result.get("long_term") or "").strip())
    )
    reason = result.get("reason") if isinstance(result, dict) else None
    if not reason and normalized == "all" and isinstance(result, dict):
        target_results = [
            item
            for item in (
                result.get("long_term_result"),
                result.get("soul_result"),
            )
            if isinstance(item, dict)
        ]
        reasons = [item.get("reason") for item in target_results if item.get("reason")]
        if reasons and len(reasons) == len(target_results):
            if all(item == "no_new_messages" for item in reasons):
                reason = "no_new_messages"
            elif all(item in {"unchanged", "no_new_messages"} for item in reasons):
                reason = "unchanged"
    if has_update:
        if result.get("soul"):
            runtime.reload_system_prompt(char)
        status = "ok"
    elif reason == "unchanged":
        status = "unchanged"
    elif reason == "no_new_messages":
        status = "current"
    else:
        status = "error"
    return {"status": status, "character": char, "result": result}


@router.post("/memory/backfill")
async def trigger_memory_backfill(character: str = None):
    """Resume archive consumers after an optional memory capability is enabled."""
    char = character or get_active()
    from ..api.ws import runtime

    targets = runtime.schedule_memory_backfill("", char)
    return {"status": "scheduled", "character": char, "targets": list(targets)}


@router.get("/memory/status")
async def get_memory_status(character: str = None):
    char = character or get_active()
    from ..core.chat_history import chat_archive_status
    from ..core.memory_policy import load_runtime_state, memory_settings
    return {
        "character": char,
        "settings": memory_settings(),
        "runtime": load_runtime_state(char),
        "archive": chat_archive_status(char),
    }


@router.get("/memory/daily/{date_str}")
async def get_daily_memory(date_str: str, character: str = None):
    char = character or get_active()
    path = settings.get_memory_dir(char) / f"{date_str}.md"
    if not path.exists():
        raise HTTPException(status_code=404, detail="该日期无日记")
    return {"date": date_str, "content": path.read_text(encoding="utf-8")}


@router.post("/characters/{name}/memory/reset")
async def reset_char_memory(name: str):
    try:
        _invalidate_character_runtime_caches(name)
        from ..api.ws import runtime
        await runtime.reset_character_records(name)
        return {"status": "ok", "character": name}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("重置角色记忆失败 [%s]: %s", name, e, exc_info=True)
        raise HTTPException(status_code=500, detail="清除记录失败，请重试。") from e
    finally:
        _invalidate_character_runtime_caches(name)


@router.get("/state")
async def get_app_state():
    from ..core.context import load_long_term, load_soul
    from ..core.state import read_status
    char = get_active()
    return {
        "active_character": char,
        "has_soul": bool(load_soul(char)),
        "has_long_term": bool(load_long_term(char)),
        "has_status": bool(read_status(char)),
    }
