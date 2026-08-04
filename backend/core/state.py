"""
状态管理模块
读取和写入 memory/{character}/status.md
"""

import logging
import json
import re
from copy import deepcopy
from pathlib import Path

from ..config import settings
from ..utils.helpers import read_markdown, write_markdown
from .wardrobe import (
    derived_absence_tags,
    normalize_wardrobe,
    wardrobe_from_tags,
)

logger = logging.getLogger(__name__)
UNINITIALIZED_MARKER = "未构建"
SCENE_VISUAL_MAX_ITEMS = 3

def _character_name(character: str) -> str:
    from .context import get_character_name
    return get_character_name(character)


def _allowed_sections(character: str) -> set[str]:
    _ = character
    return {"穿着", "场景细节"}


def get_status_path(character: str) -> Path:
    """获取角色的 status 文件路径"""
    return settings.get_memory_dir(character) / "status.md"


def get_state_snapshot_path(character: str) -> Path:
    """获取角色结构化状态快照路径。"""
    return settings.get_memory_dir(character) / "state_snapshot.json"


def read_state_snapshot(character: str) -> dict:
    """读取角色结构化状态快照；不存在时返回空结构。"""
    path = get_state_snapshot_path(character)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"读取 state_snapshot 失败: {character}: {e}")
        return {}


def capture_state_snapshot(character: str) -> dict:
    """Return a self-contained visual state snapshot for an asynchronous job."""
    status = read_status(character)
    previous = read_state_snapshot(character)
    initialized = previous.get("initialized")
    if initialized is None:
        initialized = UNINITIALIZED_MARKER not in status
    if initialized is False:
        return {
            "version": int(previous.get("version") or 0),
            "initialized": False,
            "wardrobe": None,
            "scene": None,
        }
    wardrobe = previous.get("wardrobe")
    if isinstance(wardrobe, dict):
        wardrobe = normalize_wardrobe(wardrobe)
    else:
        wardrobe = wardrobe_from_tags(_read_section_tags(status, "穿着"))
    raw_scene = previous.get("scene")
    if isinstance(raw_scene, dict):
        scene = normalize_scene(raw_scene)
    else:
        legacy_tags = previous.get("scene_tags")
        if not isinstance(legacy_tags, list):
            scene = _scene_from_status(status)
        else:
            scene = scene_from_legacy_tags(legacy_tags)
    return {
        "version": int(previous.get("version") or 0),
        "initialized": True,
        "wardrobe": deepcopy(wardrobe),
        "scene": deepcopy(scene),
    }


def read_status(character: str) -> str:
    """读取角色的当前状态"""
    path = get_status_path(character)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        default = _default_status(character)
        write_markdown(path, default)
        return default
    content = read_markdown(path)
    migrated = _strip_legacy_mood_sections(content)
    if migrated != content:
        write_markdown(path, migrated)
        logger.info("已移除旧心情状态: %s/status.md", character)
    return migrated


def write_status(character: str, content: str):
    """写入角色的状态"""
    path = get_status_path(character)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_markdown(path, _strip_legacy_mood_sections(content))
    logger.info(f"状态已更新: {character}/status.md")


def commit_world_snapshot(
    character: str,
    *,
    wardrobe: dict,
    scene: dict,
    expected_version: int,
    initialize: bool = False,
) -> tuple[dict, bool]:
    """Commit a deterministic World result against one expected version.

    The Agent never writes state files directly.  A World tool first reduces
    explicit operations in memory, then this function validates the version
    and persists the resulting canonical wardrobe and complete scene.
    """
    previous = capture_state_snapshot(character)
    actual_version = int(previous.get("version") or 0)
    if actual_version != int(expected_version):
        raise ValueError(
            f"world version conflict: expected {expected_version}, actual {actual_version}"
        )

    next_wardrobe = normalize_wardrobe(wardrobe)
    next_scene = normalize_scene(scene)
    if initialize and not _scene_is_complete(next_scene):
        raise ValueError("初始场景必须明确时间和地点")

    next_initialized = True if initialize else bool(previous.get("initialized", True))
    changed = (
        next_initialized != previous.get("initialized")
        or next_wardrobe != previous.get("wardrobe")
        or next_scene != previous.get("scene")
    )
    if not changed:
        return previous, False

    snapshot = {
        "version": actual_version + 1,
        "initialized": next_initialized,
        "wardrobe": next_wardrobe,
        "scene": next_scene,
    }
    status_updates = {
        "穿着": _wardrobe_to_status_markdown(next_wardrobe),
        "场景细节": _scene_to_status_markdown(next_scene),
    }
    next_status = _render_status_projection(character, read_status(character), status_updates)

    # Keep the structured snapshot as the machine source and status.md as its
    # readable projection.  Both use replace writes so readers never observe
    # a partially written file.
    snapshot_path = get_state_snapshot_path(character)
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_temp = snapshot_path.with_suffix(".json.tmp")
    snapshot_temp.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_status(character, next_status)
    snapshot_temp.replace(snapshot_path)
    return deepcopy(snapshot), True


def restore_world_snapshot(character: str, snapshot: dict):
    """Restore the turn-opening snapshot after an unfinalized Agent loop."""
    value = deepcopy(snapshot or {})
    path = get_state_snapshot_path(character)
    path.parent.mkdir(parents=True, exist_ok=True)
    if value.get("initialized") is False:
        restored = {
            "version": int(value.get("version") or 0),
            "initialized": False,
            "wardrobe": None,
            "scene": None,
        }
        write_status(character, _default_status(character))
    else:
        wardrobe = normalize_wardrobe(value.get("wardrobe"))
        restored = {
            "version": int(value.get("version") or 0),
            "initialized": True,
            "wardrobe": wardrobe,
            "scene": normalize_scene(value.get("scene")),
        }
        projected = _render_status_projection(character, read_status(character), {
            "穿着": _wardrobe_to_status_markdown(wardrobe),
            "场景细节": _scene_to_status_markdown(restored["scene"]),
        })
        write_status(character, projected)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(restored, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def write_uninitialized_state(character: str):
    """Create an explicit not-yet-built visual state without implying nudity."""
    write_status(character, _default_status(character))
    path = get_state_snapshot_path(character)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "version": 0,
        "initialized": False,
        "wardrobe": None,
        "scene": None,
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def is_state_initialized(character: str) -> bool:
    return bool(capture_state_snapshot(character).get("initialized"))


def _read_section_tags(status: str, section: str) -> list[str]:
    match = re.search(rf"## {re.escape(section)}\n(.*?)(?=## |\Z)", status, re.DOTALL)
    if not match:
        return []
    result = []
    for line in match.group(1).splitlines():
        value = line.strip().removeprefix("-").strip()
        values = [value]
        if section == "穿着":
            # status.md is a readable projection, not a flat tag list. Strip
            # every slot label, not only the first one: older reset paths could
            # accidentally feed an already projected line back into this
            # parser, producing recursive values such as
            # ``上身：上身：shirt、下身：skirt``.
            value = re.sub(r"(?:上身|下身|腿部|鞋子|配饰|状态)\s*：", "\n", value)
            values = re.split(r"[、\n]", value)
        for raw_value in values:
            normalized = raw_value.split("（", 1)[0].strip()
            if not normalized or normalized in {"无", UNINITIALIZED_MARKER}:
                continue
            tag = normalized.replace(" ", "_")
            if tag not in result:
                result.append(tag)
    return result


def normalize_scene(value) -> dict:
    """Return the canonical structured scene without inventing missing facts."""
    raw = value if isinstance(value, dict) else {}
    visual = raw.get("visual_environment")
    if not isinstance(visual, list):
        visual = []
    normalized_visual: list[str] = []
    for item in visual[:SCENE_VISUAL_MAX_ITEMS]:
        phrase = " ".join(str(item or "").strip().lower().split())
        if phrase and phrase not in normalized_visual:
            normalized_visual.append(phrase)
    return {
        "story_time": " ".join(str(raw.get("story_time") or "").strip().split()),
        "location": " ".join(str(raw.get("location") or "").strip().split()),
        "visual_environment": normalized_visual,
    }


def scene_from_legacy_tags(value) -> dict:
    """Read the retired ordered scene_tags format without writing it back."""
    tags = _normalize_state_tags(value if isinstance(value, list) else [])
    if len(tags) >= 2:
        return normalize_scene({
            "location": tags[0],
            "story_time": tags[1],
            "visual_environment": tags[2:],
        })
    return normalize_scene({"visual_environment": tags})


def _scene_from_status(status: str) -> dict:
    match = re.search(r"## 场景细节\n(.*?)(?=## |\Z)", status, re.DOTALL)
    if not match:
        return normalize_scene({})
    values: dict[str, str] = {}
    legacy: list[str] = []
    labels = {"故事时间": "story_time", "当前地点": "location", "可视环境": "visual_environment"}
    for line in match.group(1).splitlines():
        text = line.strip().removeprefix("-").strip()
        if not text or text in {"无", UNINITIALIZED_MARKER}:
            continue
        label, separator, content = text.partition("：")
        if separator and label in labels:
            values[labels[label]] = content.strip()
        else:
            legacy.append(text.replace(" ", "_"))
    if values:
        visual = [
            item.strip() for item in re.split(r"[、,]", values.get("visual_environment", ""))
            if item.strip() and item.strip() != "无"
        ]
        return normalize_scene({
            "story_time": values.get("story_time", ""),
            "location": values.get("location", ""),
            "visual_environment": visual,
        })
    return scene_from_legacy_tags(legacy)


def _scene_is_complete(scene: dict) -> bool:
    return bool(scene.get("story_time") and scene.get("location"))


def _scene_to_status_markdown(scene: dict) -> str:
    value = normalize_scene(scene)
    visual = "、".join(value["visual_environment"]) or "无"
    return "\n".join((
        f"- 故事时间：{value['story_time'] or '未设置'}",
        f"- 当前地点：{value['location'] or '未设置'}",
        f"- 可视环境：{visual}",
    ))


def _wardrobe_to_status_markdown(wardrobe: dict) -> str:
    """Render the canonical layered wardrobe as a readable Markdown projection.

    This deliberately avoids the legacy flat ``white``/``lace``/``panties``
    list.  The JSON snapshot remains the machine source; this is only its
    human/model-facing projection.
    """
    value = normalize_wardrobe(wardrobe)
    absence_tags = set(derived_absence_tags(value))
    if "completely_nude" in absence_tags:
        accessories = []
        for item_id in value.get("layers", {}).get("accessories", []):
            item = value.get("items", {}).get(item_id, {})
            phrase = " ".join(str(tag).replace("_", " ") for tag in item.get("tags", []))
            if phrase and phrase not in accessories:
                accessories.append(phrase)
        lines = ["- 状态：completely_nude"]
        if accessories:
            lines.append(f"- 配饰：{'、'.join(accessories)}")
        return "\n".join(lines)

    lines = []
    labels = {
        "upper": "上身",
        "lower": "下身",
        "legwear": "腿部",
        "footwear": "鞋子",
        "accessories": "配饰",
    }
    for slot in ("upper", "lower", "legwear", "footwear", "accessories"):
        phrases = []
        for item_id in value.get("layers", {}).get(slot, []):
            item = value.get("items", {}).get(item_id, {})
            phrase = " ".join(str(tag).replace("_", " ") for tag in item.get("tags", []))
            if phrase and phrase not in phrases:
                phrases.append(phrase)
        text = "、".join(phrases) if phrases else "无"
        lines.append(f"- {labels[slot]}：{text}")
    if not value.get("layers", {}).get("upper"):
        lines[0] = "- 上身：topless"
    if not value.get("layers", {}).get("lower"):
        lines[1] = "- 下身：bottomless"
    if not value.get("layers", {}).get("legwear") and not value.get("layers", {}).get("footwear"):
        lines[3] = "- 鞋子：barefoot"
    return "\n".join(lines)


def _normalize_state_tags(value: list) -> list[str]:
    result: list[str] = []
    for raw in value:
        tag = str(raw or "").strip().removeprefix("-").strip().lower().replace(" ", "_")
        if tag and tag not in result:
            result.append(tag)
    return result


def _render_status_projection(character: str, current_text: str, updates: dict[str, str]) -> str:
    """Replace the two World-owned Markdown sections with validated text."""
    result = current_text
    allowed = _allowed_sections(character)
    for section, content in updates.items():
        if section not in allowed or not isinstance(content, str):
            raise ValueError(f"invalid World status projection section: {section!r}")
        header = f"## {section}"

        if header in result:
            parts = result.split(header)
            before = parts[0]
            after_parts = parts[1].split("## ", 1)
            replacement = f"{header}\n{content.strip()}\n\n"
            if len(after_parts) > 1:
                result = before + replacement + "## " + after_parts[1]
            else:
                result = before + replacement
        else:
            result += f"\n{header}\n{content.strip()}\n"
    return result


def _default_status(character: str = "momo") -> str:
    """Return an explicit uninitialized state; no visual facts are implied."""
    char_name = _character_name(character)
    return f"""# {char_name}的状态

## 穿着
- {UNINITIALIZED_MARKER}

## 场景细节
- {UNINITIALIZED_MARKER}
"""


def _strip_legacy_mood_sections(content: str) -> str:
    """Remove obsolete mood sections while preserving all visual facts."""
    cleaned = re.sub(
        r"(?ms)\n*^##[ \t]+[^\n]*心情状态[ \t]*\n.*?(?=^##[ \t]+|\Z)",
        "\n",
        str(content or ""),
    )
    return cleaned.rstrip() + "\n"
