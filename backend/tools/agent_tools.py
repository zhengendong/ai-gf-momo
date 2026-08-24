"""Strict native schemas for reply publication and runtime capabilities."""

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


def momo_response_tool_schema(*, interaction_mode: str = "chat") -> dict:
    action_limit = 360 if (
        interaction_mode.startswith("initial_scene") or interaction_mode == "scene_transition"
    ) else 160
    speech_schema = (
        {"type": ["string", "null"]}
        if interaction_mode == "initial_scene_player_first"
        else {"type": "string", "minLength": 1}
    )
    return _function(
        "reply_publish",
        "立即发布本轮不可修改的动作和自然台词。发布后仍可继续调用 World、图片或记忆能力。",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "minLength": 1, "maxLength": action_limit},
                "speech": speech_schema,
                "soul_candidate": {"type": ["string", "null"]},
                "persist_context": {"type": "boolean"},
            },
            "required": ["action", "speech", "soul_candidate", "persist_context"],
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


def world_commit_tool_schema() -> dict:
    wardrobe = wardrobe_projection_schema()
    wardrobe["type"] = ["object", "null"]
    scene = scene_projection_schema()
    scene["type"] = ["object", "null"]
    return _function(
        "world_commit",
        "对账已发布回复中明确完成的持久服饰或场景变化；没有变化时应调用 world_no_change。",
        {
            "type": "object",
            "properties": {
                "expected_version": {"type": "integer", "minimum": 0},
                "wardrobe": wardrobe,
                "scene": scene,
            },
            "required": ["expected_version", "wardrobe", "scene"],
            "additionalProperties": False,
        },
    )


def world_no_change_tool_schema() -> dict:
    return _function(
        "world_no_change",
        "明确确认已发布回复没有完成任何持久服饰、故事时间、地点或可视环境变化。",
        {
            "type": "object",
            "properties": {"expected_version": {"type": "integer", "minimum": 0}},
            "required": ["expected_version"],
            "additionalProperties": False,
        },
    )


def image_request_tool_schema() -> dict:
    return _function(
        "image_request",
        (
            "请求把已发布回复与已对账 World 交给后台图片导演。适用于：观看请求已被角色答应且 action 已实际展示；"
            "角色主动完成有意义的可视变化；亲密或色情剧情出现新的可视发展。角色拒绝、推迟、仅语言暗示或没有新增画面时不调用。"
            "只表达交付图片的决定，不生成提示词。"
        ),
        {
            "type": "object",
            "properties": {
                "state_version": {"type": "integer", "minimum": 0},
                "reason": {"type": "string", "minLength": 1, "maxLength": 200},
            },
            "required": ["state_version", "reason"],
            "additionalProperties": False,
        },
    )


def skill_load_tool_schema() -> dict:
    return _function(
        "skill_load",
        (
            "加载 image_generation 生图能力。以下任一条件成立时必须加载：观看请求已被角色答应且 action 已实际展示；"
            "角色主动完成有意义的可视变化；亲密或色情剧情出现新的可视发展。加载后继续调用 image_request。"
        ),
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": ["image_generation"]},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    )


def image_skip_tool_schema() -> dict:
    return _function(
        "image_skip",
        (
            "明确决定本轮不生图。仅适用于角色拒绝或推迟观看请求、action 尚未实际展示、"
            "普通寒暄、只有语言暗示、重复既有画面或没有新增可视内容。"
        ),
        {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "minLength": 1, "maxLength": 200},
            },
            "required": ["reason"],
            "additionalProperties": False,
        },
    )


def memory_propose_tool_schema() -> dict:
    return _function(
        "memory_propose",
        "仅为明确且会影响未来互动的重要长期事实提交审核候选；临时情绪、当前服饰场景和普通剧情不得提交。",
        {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": [
                    "user_profile", "preference", "boundary", "commitment",
                    "relationship_milestone", "stable_experience", "recurring_pattern",
                ]},
                "candidate": {"type": "string", "minLength": 1, "maxLength": 500},
                "basis": {"type": "string", "enum": ["user_explicit", "agent_inferred"]},
                "evidence_message_ids": {
                    "type": "array", "items": {"type": "string", "minLength": 1},
                    "minItems": 1, "maxItems": 6, "uniqueItems": True,
                },
                "review": {"type": "string", "enum": ["immediate", "next_cycle"]},
            },
            "required": ["category", "candidate", "basis", "evidence_message_ids", "review"],
            "additionalProperties": False,
        },
    )


def turn_complete_tool_schema() -> dict:
    return _function(
        "turn_complete",
        "在所有前台回合义务已完成后结束能力循环。图片、Soul 和 Memory 后台任务不阻塞完成。",
        {"type": "object", "properties": {}, "additionalProperties": False},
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


def agent_tool_schemas(*, interaction_mode: str = "chat") -> list[dict]:
    """Return the sole first-stage response schema used for context estimation."""
    return [deepcopy(momo_response_tool_schema(interaction_mode=interaction_mode))]
