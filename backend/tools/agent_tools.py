"""Strict native function schemas exposed to the controlling Momo Agent."""

from __future__ import annotations

from copy import deepcopy


_INTERNAL_NAMES = {
    "world_inspect": "world.inspect",
    "world_initialize": "world.initialize",
    "wardrobe_remove": "wardrobe.remove",
    "wardrobe_wear": "wardrobe.wear",
    "wardrobe_replace": "wardrobe.replace",
    "scene_set": "scene.set",
    "skill_load": "skill.load",
    "turn_finalize": "turn.finalize",
    "image_create": "image.create",
    "image_cancel": "image.cancel",
}


def internal_tool_name(provider_name: str) -> str:
    """Map provider-safe function names onto the runtime's domain names."""
    try:
        return _INTERNAL_NAMES[provider_name]
    except KeyError as exc:
        raise ValueError(f"unknown native tool: {provider_name or '<empty>'}") from exc


def provider_tool_name(internal_name: str) -> str:
    """Return the native function name for probes and transport adapters."""
    for provider_name, current_name in _INTERNAL_NAMES.items():
        if current_name == internal_name:
            return provider_name
    raise ValueError(f"unknown runtime tool: {internal_name or '<empty>'}")


def agent_tool_schemas(
    active_skills: set[str] | None = None,
    *,
    initializing: bool = False,
    interaction_mode: str = "chat",
) -> list[dict]:
    """Return tools valid for the current World phase and loaded skills."""
    if initializing:
        names = ["world_inspect", "world_initialize"]
    else:
        names = [
            "world_inspect",
            "wardrobe_remove",
            "wardrobe_wear",
            "wardrobe_replace",
            "scene_set",
            "skill_load",
            "turn_finalize",
        ]
        if "image_generation" in (active_skills or set()):
            names.extend(["image_create", "image_cancel"])
    schemas = [deepcopy(_SCHEMAS[name]) for name in names]
    if not initializing and interaction_mode == "chat":
        finalize = next(item for item in schemas if item["function"]["name"] == "turn_finalize")
        finalize["function"]["description"] += (
            " 普通聊天从当前 World 连续推进；若本轮确实到达新地点、故事时间明确推进"
            "或可视环境已经改变，先用 scene_set 提交完整新场景，再写成已经发生。"
        )
    return schemas


def _function(name: str, description: str, parameters: dict) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": parameters,
        },
    }


def _garment_schema(*, with_slots: bool) -> dict:
    properties = {
        "id": {
            "type": "string",
            "minLength": 1,
            "description": "本件衣物在当前 World 中稳定、简短且唯一的英文 ID。",
        },
        "category": {
            "type": "string",
            "enum": ["underwear", "outerwear", "legwear", "footwear", "accessory"],
        },
        "tag": {
            "type": "string",
            "minLength": 1,
            "description": "一个完整精简的英文衣物短语，如 white_lace_panties；不要拆成多个属性。",
        },
    }
    required = ["id", "category", "tag"]
    if with_slots:
        properties["slots"] = {
            "type": "array",
            "items": {
                "type": "string",
                "enum": ["upper", "lower", "legwear", "footwear", "accessories"],
            },
            "minItems": 1,
            "maxItems": 2,
            "uniqueItems": True,
            "description": "衣物实际占据的合法槽位；连衣裙等可同时占 upper 和 lower。",
        }
        properties["position"] = {
            "type": "string",
            "enum": ["innermost", "outermost"],
        }
        required.extend(["slots", "position"])
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def _wardrobe_schema() -> dict:
    properties = {}
    for slot in ("upper", "lower", "legwear", "footwear", "accessories"):
        properties[slot] = {
            "type": "array",
            "items": _garment_schema(with_slots=False),
            "maxItems": 6 if slot == "accessories" else 4,
            "description": (
                "该槽位衣物，顺序必须从内到外。空数组明确表示该槽位没有衣物。"
                "同一件连体衣物占多个槽位时，在每个槽位使用相同 id/category/tag。"
            ),
        }
    return {
        "type": "object",
        "properties": properties,
        "required": ["upper", "lower", "legwear", "footwear", "accessories"],
        "additionalProperties": False,
    }


def _scene_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "story_time": {
                "type": "string",
                "minLength": 1,
                "description": "虚拟剧情中的时间或时间段，如 放学后的傍晚；这是剧情事实，不是生图标签。",
            },
            "location": {
                "type": "string",
                "minLength": 1,
                "description": "角色实际所在的具体地点，如 学姐家玄关；这是剧情事实，不是生图标签。",
            },
            "visual_environment": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
                "maxItems": 3,
                "uniqueItems": True,
                "description": "零到三个能直接画出的英文环境短语；不写人物关系、地点归属或故事时间。",
            },
        },
        "required": ["story_time", "location", "visual_environment"],
        "additionalProperties": False,
    }


_EMPTY_OBJECT = {"type": "object", "properties": {}, "additionalProperties": False}

_SCHEMAS = {
    "world_inspect": _function(
        "world_inspect",
        "Observe the authoritative current World, including version, scene and wardrobe item IDs.",
        _EMPTY_OBJECT,
    ),
    "world_initialize": _function(
        "world_initialize",
        "仅在 World 未初始化时，一次原子建立完整穿着与故事时间地点。五个服饰槽必须全部明确，空槽使用空数组。",
        {
            "type": "object",
            "properties": {
                "expected_version": {"type": "integer", "minimum": 0},
                "wardrobe": _wardrobe_schema(),
                "scene": _scene_schema(),
            },
            "required": ["expected_version", "wardrobe", "scene"],
            "additionalProperties": False,
        },
    ),
    "wardrobe_remove": _function(
        "wardrobe_remove",
        "脱下当前 World 中的一件真实衣物。先依据 World Observation 使用准确 item_id。",
        {
            "type": "object",
            "properties": {
                "expected_version": {"type": "integer", "minimum": 0},
                "item_id": {"type": "string", "minLength": 1},
            },
            "required": ["expected_version", "item_id"],
            "additionalProperties": False,
        },
    ),
    "wardrobe_wear": _function(
        "wardrobe_wear",
        "在当前穿着上增加一件明确衣物；服饰事实成功提交后才算已经穿上。",
        {
            "type": "object",
            "properties": {
                "expected_version": {"type": "integer", "minimum": 0},
                "garment": _garment_schema(with_slots=True),
            },
            "required": ["expected_version", "garment"],
            "additionalProperties": False,
        },
    ),
    "wardrobe_replace": _function(
        "wardrobe_replace",
        "原子替换完整穿着。五个槽位必须全部给出；每个数组按从内到外排列，空数组表示该槽位没有衣物。",
        {
            "type": "object",
            "properties": {
                "expected_version": {"type": "integer", "minimum": 0},
                "wardrobe": _wardrobe_schema(),
            },
            "required": ["expected_version", "wardrobe"],
            "additionalProperties": False,
        },
    ),
    "scene_set": _function(
        "scene_set",
        "当剧情实际进入不同的时间、地点或可视环境时，原子提交变化后的完整场景事实。"
        "剧情时间和地点不直接用于生图。",
        {
            "type": "object",
            "properties": {
                "expected_version": {"type": "integer", "minimum": 0},
                "scene": _scene_schema(),
            },
            "required": ["expected_version", "scene"],
            "additionalProperties": False,
        },
    ),
    "skill_load": _function(
        "skill_load",
        "加载按需能力。若用户明确要求看角色、情景或身体部位，服饰/场景已变化，或亲密色情剧情有新的可视发展，必须加载 image_generation 来交付真实图片，不能用文字展示代替。",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": ["image_generation"]},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    ),
    "turn_finalize": _function(
        "turn_finalize",
        "结束本轮。仅在所有必要行动均成功后调用；若本轮语义要求真实图片，必须已完成 skill_load(image_generation) 和 image_create，文字描写不能替代图片。",
        {
            "type": "object",
            "properties": {
                "reply": {"type": "string"},
                "soul_candidate": {"type": ["string", "null"]},
                "persist_context": {"type": "boolean"},
                "observed_world_version": {"type": "integer"},
                "grounded_receipts": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": [
                "reply",
                "soul_candidate",
                "persist_context",
                "observed_world_version",
                "grounded_receipts",
            ],
            "additionalProperties": False,
        },
    ),
    "image_create": _function(
        "image_create",
        "Freeze one image intent against the current committed World. The character remains the sole subject.",
        {
            "type": "object",
            "properties": {
                "state_version": {"type": "integer"},
                "render_intent": {"type": "string"},
                "camera": {
                    "type": "object",
                    "properties": {
                        "view": {"type": "string"},
                        "angle": {"type": ["string", "null"]},
                        "pov": {"type": "boolean"},
                    },
                    "required": ["view"],
                    "additionalProperties": False,
                },
                "action": {
                    "type": "object",
                    "properties": {
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "text": {"type": ["string", "null"]},
                    },
                    "required": ["tags"],
                    "additionalProperties": False,
                },
                "environment": {"type": "string"},
            },
            "required": ["state_version", "render_intent", "camera", "action", "environment"],
            "additionalProperties": False,
        },
    ),
    "image_cancel": _function(
        "image_cancel",
        "Cancel the pending image intent so the World can be changed or the turn can finish without an image.",
        _EMPTY_OBJECT,
    ),
}
