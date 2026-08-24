"""Strict native schemas for the staged turn pipeline."""

from __future__ import annotations

from copy import deepcopy


def _function(name: str, description: str, parameters: dict) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description, "parameters": parameters,
    }}


def _garment_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "id": {"type": "string", "minLength": 1},
            "category": {"type": "string", "enum": [
                "underwear", "outerwear", "legwear", "footwear", "accessory",
            ]},
            "tag": {"type": "string", "minLength": 1,
                    "description": "一个完整精简的英文衣物短语，如 white_lace_panties。"},
        },
        "required": ["id", "category", "tag"],
        "additionalProperties": False,
    }


def wardrobe_projection_schema() -> dict:
    properties = {}
    for slot in ("upper", "lower", "legwear", "footwear", "accessories"):
        properties[slot] = {
            "type": "array",
            "items": _garment_schema(),
            "maxItems": 6 if slot == "accessories" else 4,
            "description": (
                "该槽位投影后的完整衣物，按从内到外排列。空数组表示没有衣物；"
                "连体衣物在多个槽位使用相同 id/category/tag。"
            ),
        }
    return {
        "type": "object",
        "properties": properties,
        "required": ["upper", "lower", "legwear", "footwear", "accessories"],
        "additionalProperties": False,
    }


def scene_projection_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "story_time": {"type": "string", "minLength": 1},
            "location": {"type": "string", "minLength": 1},
            "visual_environment": {
                "type": "array", "items": {"type": "string", "minLength": 1},
                "maxItems": 3, "uniqueItems": True,
            },
        },
        "required": ["story_time", "location", "visual_environment"],
        "additionalProperties": False,
    }


def momo_response_tool_schema(
    *, image_generation_enabled: bool, interaction_mode: str = "chat",
) -> dict:
    action_limit = 360 if (
        interaction_mode.startswith("initial_scene") or interaction_mode == "scene_transition"
    ) else 160
    speech_schema = (
        {"type": ["string", "null"], "maxLength": 180}
        if interaction_mode == "initial_scene_player_first"
        else {"type": "string", "minLength": 1, "maxLength": 180}
    )
    image_schema = (
        {"type": "boolean"} if image_generation_enabled
        else {"type": "boolean", "enum": [False]}
    )
    return _function(
        "turn_respond",
        "提交本轮不可修改的动作、核心台词和是否生图的决定。此步骤不更新 World，也不生成图片提示词。",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "minLength": 1, "maxLength": action_limit},
                "speech": speech_schema,
                "image_intent": image_schema,
                "soul_candidate": {"type": ["string", "null"]},
                "persist_context": {"type": "boolean"},
            },
            "required": ["action", "speech", "image_intent", "soul_candidate", "persist_context"],
            "additionalProperties": False,
        },
    )


def world_projection_tool_schema(*, initializing: bool, establishment: bool = False) -> dict:
    nullable_wardrobe = wardrobe_projection_schema()
    nullable_wardrobe["type"] = ["object", "null"]
    nullable_scene = scene_projection_schema()
    nullable_scene["type"] = ["object", "null"]
    return _function(
        "world_project",
        (
            "在开场或转场回复之前建立即将成立的客观 World。"
            if establishment
            else "把固定的 action/speech 投影为回合结束后的 World；只提交已完成的持久变化。"
        ),
        {
            "type": "object",
            "properties": {
                "expected_version": {"type": "integer", "minimum": 0},
                "wardrobe": wardrobe_projection_schema() if initializing else nullable_wardrobe,
                "scene": scene_projection_schema() if initializing else nullable_scene,
            },
            "required": ["expected_version", "wardrobe", "scene"],
            "additionalProperties": False,
        },
    )


def image_direction_tool_schema() -> dict:
    return _function(
        "image_direct",
        "根据固定回复和冻结 World 生成镜头语义；不能改变回复、World 或是否生图的决定。",
        {
            "type": "object",
            "properties": {
                "render_intent": {"type": "string", "minLength": 1, "maxLength": 240},
                "camera": {
                    "type": "object",
                    "properties": {
                        "view": {"type": "string", "minLength": 1},
                        "angle": {"type": ["string", "null"]},
                        "pov": {"type": "boolean"},
                    },
                    "required": ["view", "angle", "pov"],
                    "additionalProperties": False,
                },
                "action": {
                    "type": "object",
                    "properties": {
                        "tags": {"type": "array", "items": {"type": "string"},
                                 "maxItems": 6, "uniqueItems": True},
                        "text": {"type": ["string", "null"]},
                    },
                    "required": ["tags", "text"],
                    "additionalProperties": False,
                },
                "environment": {"type": "string", "minLength": 1},
            },
            "required": ["render_intent", "camera", "action", "environment"],
            "additionalProperties": False,
        },
    )


def agent_tool_schemas(
    active_skills=None, *, initializing: bool = False,
    interaction_mode: str = "chat", image_generation_enabled: bool = True,
) -> list[dict]:
    """Return the sole first-stage response schema used for context estimation."""
    _ = active_skills, initializing
    return [deepcopy(momo_response_tool_schema(
        image_generation_enabled=image_generation_enabled,
        interaction_mode=interaction_mode,
    ))]
