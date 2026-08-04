"""Exercise the single-Agent conversation runtime with isolated fakes."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.core.chat_history import read_chat_history
from backend.core.context import load_conversation_summary
from backend.core.background_tasks import bg_tasks
from backend.core.runtime import AgentRuntime
from backend.core.state import is_state_initialized, read_status, write_uninitialized_state
from backend.models.schemas import StreamChunk
from backend.tools.agent_tools import provider_tool_name

CHARACTER = "probe"


class FakeLLM:
    def __init__(self, replies: list):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def _record_and_next(self, system: str, user: str, kwargs: dict):
        self.calls.append({
            "system": system or "",
            "system_len": len(system or ""),
            "user_len": len(user or ""),
            "user": user or "",
            "user_preview": (user or "")[-1600:],
            "kwargs": kwargs,
        })
        if not self.replies:
            raise RuntimeError("FakeLLM has no more replies")
        item = self.replies.pop(0)
        if callable(item):
            item = item(system, user, self)
        return item

    async def chat_prompt(self, system: str, user: str, **kwargs) -> str:
        item = self._record_and_next(system, user, kwargs)
        return item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)

    async def tool_call(self, *, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        system = str(messages[0].get("content") or "") if messages else ""
        chain = "\n".join(
            value if isinstance(value := message.get("content"), str)
            else json.dumps(value, ensure_ascii=False)
            for message in messages[1:]
        )
        item = self._record_and_next(system, chain, {**kwargs, "tools": tools, "messages": messages})
        return native_tool_message(item)


def native_tool_message(action) -> dict:
    """Translate the probes' readable runtime action into provider tool_calls."""
    if isinstance(action, dict) and "tool_calls" in action:
        return action
    if not isinstance(action, dict) or "tool" not in action:
        return {"content": action if isinstance(action, str) else json.dumps(action, ensure_ascii=False)}
    return {
        "content": None,
        "tool_calls": [{
            "id": "call_probe",
            "type": "function",
            "function": {
                "name": provider_tool_name(str(action["tool"])),
                "arguments": json.dumps(action.get("arguments", {}), ensure_ascii=False),
            },
        }],
    }


class FakeComfy:
    def build_workflow(self, **kwargs):
        return {"prompt": kwargs.get("prompt", "")}

    async def submit_and_wait(self, workflow, *args, **kwargs):
        return "fake_prompt_id", {
            "outputs": {"1": {"images": [{"filename": "probe.png", "subfolder": ""}]}}
        }

    async def get_image(self, filename, subfolder="", folder_type="output"):
        return b"\x89PNG\r\n\x1a\n"


class CapturingSender:
    def __init__(self):
        self.chunks: list[StreamChunk] = []

    async def send_chunk(self, session_id: str, chunk: StreamChunk, character: str | None = None):
        if character and not chunk.character:
            chunk.character = character
        self.chunks.append(chunk)


def write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def setup_temp_app(root: Path):
    settings.base_dir = root
    write(root / "config" / "agent.md", (ROOT / "config" / "agent.md").read_text(encoding="utf-8"))
    shutil.copytree(ROOT / "config" / "knowledge", root / "config" / "knowledge", dirs_exist_ok=True)
    shutil.copytree(ROOT / "config" / "skills", root / "config" / "skills", dirs_exist_ok=True)
    write(root / "config" / "settings.json", json.dumps({
        "active_character": CHARACTER,
        "context": {"max_tokens": 16000, "compress_at": 0.85},
        "memory": {"turns_per_condense": 0, "vector_recall_enabled": False, "retention_days": 0},
    }, ensure_ascii=False, indent=2))
    char_dir = root / "characters" / CHARACTER
    if char_dir.exists():
        shutil.rmtree(char_dir, ignore_errors=True)
    write(char_dir / "profile.json", json.dumps({
        "name": "探针",
        "avatar": "T",
        "gender": "female",
        "visual_anchor": {
            "role_tags": "1girl, solo",
            "body_tags": "petite",
            "appearance_tags": "black_hair, brown_eyes",
        },
    }, ensure_ascii=False, indent=2))
    write(char_dir / "identity.md", "你叫探针，只用于运行时测试。")
    write(char_dir / "user.json", json.dumps({
        "gender": "male",
        "user_pet_name": "测试员",
    }, ensure_ascii=False))
    write(char_dir / "memory" / "status.md", """# 探针的状态
## 穿着
- white_shirt
- black_pleated_skirt
- black_mary_jane_shoes
- white_thighhighs

## 场景细节
- bedroom
- indoors
- evening
- warm_lighting
""")
    write(char_dir / "memory" / "state_snapshot.json", json.dumps({
        "version": 0,
        "initialized": True,
        "scene": {
            "story_time": "evening",
            "location": "bedroom",
            "visual_environment": ["indoors", "warm lighting"],
        },
    }, ensure_ascii=False, indent=2))
    write(char_dir / "memory" / "chat_history.json", json.dumps({"messages": []}, ensure_ascii=False))
    write(char_dir / "memory" / "long_term.md", "# 长期记忆\n\n- 动态长期记忆探针。\n")


async def run_case(name: str, messages: list[str], llm_outputs: list):
    sender = CapturingSender()
    llm = FakeLLM(llm_outputs)
    runtime = AgentRuntime(llm, FakeComfy(), sender)
    durations = []
    for message in messages:
        started = time.perf_counter()
        await runtime.handle_message(f"{name}_session", CHARACTER, message)
        durations.append(time.perf_counter() - started)
        await asyncio.sleep(0)
    if bg_tasks.active_count:
        await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)

    history = read_chat_history(CHARACTER)
    previews = [call["user_preview"] for call in llm.calls]
    usage_chunks = [chunk for chunk in sender.chunks if chunk.type == "context_usage"]
    context_usage = json.loads(usage_chunks[-1].content) if usage_chunks else {}
    return {
        "case": name,
        "llm_calls": len(llm.calls),
        "llm_user_lengths": [call["user_len"] for call in llm.calls],
        "durations_ms": [round(value * 1000, 1) for value in durations],
        "checks": {
            "history_role_order": [item.get("role") for item in history[:4]],
            "chunk_type_order": [chunk.type for chunk in sender.chunks],
            "image_count": sum(chunk.type == "image" for chunk in sender.chunks),
            "context_usage": context_usage,
            "second_prompt_has_first_turn": len(previews) >= 2 and "蓝莓" in previews[1],
            "world_is_objective": bool(llm.calls) and "本轮开始时的客观视觉事实" in llm.calls[0]["user"],
            "long_term_is_dynamic": bool(llm.calls)
            and "动态长期记忆探针" in llm.calls[0]["user"]
            and "动态长期记忆探针" not in llm.calls[0]["system"],
            "summary_empty": not load_conversation_summary(CHARACTER).strip(),
            "all_outputs_consumed": not llm.replies,
            "first_tool_names": [
                tool["function"]["name"]
                for tool in (llm.calls[0]["kwargs"].get("tools") if llm.calls else [])
            ],
        },
    }


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_probe_") as tmp:
            root = Path(tmp)
            results = []

            setup_temp_app(root)
            normal = await run_case("normal_chat", ["现在正常回复一句"], [{
                "tool": "turn.finalize",
                "arguments": {
                    "reply": "收到，我正常回复一句。",
                    "soul_candidate": None,
                    "persist_context": True,
                    "observed_world_version": 0,
                    "grounded_receipts": [],
                },
            }])
            assert normal["llm_calls"] == 1 and normal["checks"]["image_count"] == 0
            assert normal["checks"]["long_term_is_dynamic"]
            assert normal["checks"]["context_usage"]["used_tokens"] > 0
            assert normal["checks"]["context_usage"]["max_tokens"] == 16000
            assert normal["checks"]["context_usage"]["estimated"] is True
            results.append(normal)

            setup_temp_app(root)

            def finalize_chat_scene(_system, user, _fake):
                receipt = re.findall(r'"receipt_id": "(world_[a-f0-9]+)"', user)[-1]
                return {"tool": "turn.finalize", "arguments": {
                    "reply": "我们穿过街口，已经来到热闹的小吃街。",
                    "soul_candidate": None,
                    "persist_context": True,
                    "observed_world_version": 1,
                    "grounded_receipts": [receipt],
                }}

            chat_scene = await run_case("chat_scene_update", ["我们去小吃街，到了以后逛一逛"], [
                {"tool": "scene.set", "arguments": {
                    "expected_version": 0,
                    "scene": {
                        "story_time": "night",
                        "location": "snack_street",
                        "visual_environment": ["busy snack street", "colorful food stalls"],
                    },
                }},
                {"tool": "skill.load", "arguments": {"name": "image_generation"}},
                {"tool": "image.create", "arguments": {
                    "state_version": 1,
                    "render_intent": "抵达小吃街后的当前画面",
                    "camera": {"view": "medium_shot", "pov": False},
                    "action": {"tags": ["walking"], "text": "walking past colorful food stalls"},
                    "environment": "busy snack street at night",
                }},
                finalize_chat_scene,
            ])
            assert chat_scene["llm_calls"] == 4
            assert "scene_set" in chat_scene["checks"]["first_tool_names"]
            assert "snack_street" in read_status(CHARACTER)
            assert chat_scene["checks"]["image_count"] == 1
            assert "scene_divider" not in chat_scene["checks"]["chunk_type_order"]
            assert (
                chat_scene["checks"]["context_usage"]["used_tokens"]
                > normal["checks"]["context_usage"]["used_tokens"]
            )
            chat_scene_history = json.loads(
                (root / "characters" / CHARACTER / "images" / "_history.json").read_text(
                    encoding="utf-8"
                )
            )
            assert chat_scene_history[-1]["generation"]["state_version"] == 1
            assert "busy snack street" in chat_scene_history[-1]["prompt"]
            results.append(chat_scene)

            setup_temp_app(root)

            def finalize_world(_system, user, _fake):
                receipt = re.findall(r'"receipt_id": "(world_[a-f0-9]+)"', user)[-1]
                return {"tool": "turn.finalize", "arguments": {
                    "reply": "她把丝袜褪下，放到了床边。",
                    "soul_candidate": None,
                    "persist_context": True,
                    "observed_world_version": 1,
                    "grounded_receipts": [receipt],
                }}

            changed = await run_case("world_state_change", ["脱掉丝袜"], [
                {"tool": "wardrobe.remove", "arguments": {
                    "expected_version": 0,
                    "item_id": "legwear_1",
                }},
                {"tool": "skill.load", "arguments": {"name": "image_generation"}},
                {"tool": "image.create", "arguments": {
                    "state_version": 1,
                    "render_intent": "脱下丝袜后的当前画面",
                    "camera": {"view": "full_shot", "pov": False},
                    "action": {"tags": ["standing"], "text": "standing after removing her thighhighs"},
                    "environment": "bedroom",
                }},
                finalize_world,
            ])
            assert changed["llm_calls"] == 4 and changed["checks"]["image_count"] == 1
            assert "white_thighhighs" not in read_status(CHARACTER)
            results.append(changed)

            setup_temp_app(root)
            two_turn = await run_case("two_turn_memory", ["记住暗号是蓝莓", "刚才暗号是什么"], [
                {"tool": "turn.finalize", "arguments": {
                    "reply": "我记住了，暗号是蓝莓。", "soul_candidate": None,
                    "persist_context": True, "observed_world_version": 0, "grounded_receipts": [],
                }},
                {"tool": "turn.finalize", "arguments": {
                    "reply": "刚才暗号是蓝莓。", "soul_candidate": None,
                    "persist_context": True, "observed_world_version": 0, "grounded_receipts": [],
                }},
            ])
            assert two_turn["checks"]["second_prompt_has_first_turn"]
            results.append(two_turn)

            setup_temp_app(root)
            sender = CapturingSender()

            def finalize_scene(_system, user, _fake):
                receipt = re.findall(r'"receipt_id": "(world_[a-f0-9]+)"', user)[-1]
                return {"tool": "turn.finalize", "arguments": {
                    "reply": "几天后的午后，她站在教学楼走廊朝你挥手。",
                    "soul_candidate": None, "persist_context": True,
                    "observed_world_version": 1, "grounded_receipts": [receipt],
                }}

            def set_scene_after_required_observation(_system, user, _fake):
                assert "scene transition cannot finalize before scene.set succeeds" in user
                return {"tool": "scene.set", "arguments": {
                    "expected_version": 0,
                    "scene": {
                        "story_time": "afternoon",
                        "location": "school_hallway",
                        "visual_environment": ["school hallway"],
                    },
                }}

            llm = FakeLLM([
                {"tool": "turn.finalize", "arguments": {
                    "reply": "没有提交新场景就尝试结束。",
                    "soul_candidate": None,
                    "persist_context": True,
                    "observed_world_version": 0,
                    "grounded_receipts": [],
                }},
                set_scene_after_required_observation,
                {"tool": "skill.load", "arguments": {"name": "image_generation"}},
                {"tool": "image.create", "arguments": {
                    "state_version": 1,
                    "render_intent": "学校走廊重逢的新场景",
                    "camera": {"view": "medium_shot", "pov": False},
                    "action": {"tags": ["waving"], "text": "waving in the school hallway"},
                    "environment": "school hallway, afternoon",
                }},
                finalize_scene,
            ])
            runtime = AgentRuntime(llm, FakeComfy(), sender)
            await runtime.handle_scene_transition("scene_session", CHARACTER, mode="manual", concept="学校重逢")
            if bg_tasks.active_count:
                await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)
            chunk_types = [chunk.type for chunk in sender.chunks]
            assert "scene_set" in {
                tool["function"]["name"] for tool in llm.calls[0]["kwargs"]["tools"]
            }
            assert "school_hallway" in read_status(CHARACTER)
            assert chunk_types.index("state_update") < chunk_types.index("scene_divider")
            assert any(chunk.type == "image" for chunk in sender.chunks)
            assert len(llm.calls) == 5
            results.append({"case": "scene_transition", "llm_calls": len(llm.calls)})

            setup_temp_app(root)
            write_uninitialized_state(CHARACTER)
            sender = CapturingSender()

            def finalize_initial(_system, user, _fake):
                receipt = re.findall(r'"receipt_id": "(world_[a-f0-9]+)"', user)[-1]
                return {"tool": "turn.finalize", "arguments": {
                    "reply": "雨日下午，她穿着针织开衫和长裙站在旧书店里。",
                    "soul_candidate": None, "persist_context": True,
                    "observed_world_version": 1, "grounded_receipts": [receipt],
                }}

            valid_initial = {"tool": "world.initialize", "arguments": {
                "expected_version": 0,
                "wardrobe": {
                    "upper": [{"id": "cardigan", "category": "outerwear", "tag": "cream_cardigan"}],
                    "lower": [{"id": "skirt", "category": "outerwear", "tag": "brown_long_skirt"}],
                    "legwear": [{"id": "socks", "category": "legwear", "tag": "white_ankle_socks"}],
                    "footwear": [{"id": "shoes", "category": "footwear", "tag": "beige_canvas_shoes"}],
                    "accessories": [],
                },
                "scene": {
                    "story_time": "rainy_afternoon",
                    "location": "bookstore",
                    "visual_environment": ["old bookstore", "rainy windows"],
                },
            }}

            def retry_valid_initial(_system, user, _fake):
                assert '"success": false' in user and "missing required fields" in user
                return valid_initial

            llm = FakeLLM([
                {"tool": "world.initialize", "arguments": {
                    "expected_version": 0,
                    "wardrobe": {
                        "upper": [], "lower": [], "legwear": [], "footwear": [],
                    },
                    "scene": {
                        "story_time": "rainy_afternoon",
                        "location": "bookstore",
                        "visual_environment": ["old bookstore", "rainy windows"],
                    },
                }},
                retry_valid_initial,
                {"tool": "skill.load", "arguments": {"name": "image_generation"}},
                {"tool": "image.create", "arguments": {
                    "state_version": 1,
                    "render_intent": "雨日下午旧书店里的故事开场",
                    "camera": {"view": "full_shot", "pov": False},
                    "action": {"tags": ["standing"], "text": "standing among bookshelves"},
                    "environment": "old bookstore, rainy afternoon",
                }},
                finalize_initial,
            ])
            runtime = AgentRuntime(llm, FakeComfy(), sender)
            await runtime.handle_initial_scene("initial_session", CHARACTER)
            if bg_tasks.active_count:
                await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)
            chunk_types = [chunk.type for chunk in sender.chunks]
            assert is_state_initialized(CHARACTER)
            assert chunk_types.index("state_update") < chunk_types.index("scene_divider")
            assert "image" in chunk_types
            results.append({"case": "initial_scene", "llm_calls": len(llm.calls)})

            print(json.dumps(results, ensure_ascii=False, indent=2))
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
