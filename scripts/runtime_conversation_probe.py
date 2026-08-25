"""Exercise reply-first capability runtime with isolated fakes."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.agents.image_director import ImageDirectionError
from backend.core.background_tasks import bg_tasks
from backend.core.chat_history import read_chat_history
from backend.core.runtime import AgentRuntime
from backend.core.state import read_status
from backend.models.schemas import StreamChunk

CHARACTER = "probe"


class FakeLLM:
    def __init__(self, replies: list[dict]):
        self.replies = list(replies)
        self.calls: list[dict] = []

    async def tool_call(self, *, messages: list[dict], tools: list[dict], **kwargs) -> dict:
        self.calls.append({"messages": messages, "tools": tools, "kwargs": kwargs})
        if not self.replies:
            raise RuntimeError("FakeLLM has no more replies")
        item = self.replies.pop(0)
        self.calls[-1]["returned_tool"] = item["tool"]
        return native_tool_message(item)

    async def chat_prompt(self, system: str, user: str, **kwargs) -> str:
        raise AssertionError("capability runtime probe did not expect a text completion")


def native_tool_message(action: dict) -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": "call_probe",
            "type": "function",
            "function": {
                "name": action["tool"],
                "arguments": json.dumps(action.get("arguments", {}), ensure_ascii=False),
            },
        }],
    }


class FakeComfy:
    def __init__(self):
        self.prompts: list[str] = []

    def build_workflow(self, **kwargs):
        self.prompts.append(str(kwargs.get("prompt") or ""))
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


class FailingImageDirector:
    async def create_job(self, **kwargs):
        raise ImageDirectionError("provider payload was truncated")


def write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def setup_temp_app(root: Path):
    settings.base_dir = root
    for name in (
        "agent.md", "world_establisher.md", "world_projector.md",
        "image_prompting_agent.md",
    ):
        write(root / "config" / name, (ROOT / "config" / name).read_text(encoding="utf-8"))
    write(root / "config" / "settings.json", json.dumps({
        "active_character": CHARACTER,
        "context": {"max_tokens": 16000, "compress_at": 0.85},
        "memory": {
            "long_term_turns_per_refresh": 0,
            "soul_turns_per_refresh": 0,
            "vector_recall_enabled": False,
        },
        "image_generation": {"enabled": True},
    }, ensure_ascii=False, indent=2))
    char_dir = root / "characters" / CHARACTER
    if char_dir.exists():
        shutil.rmtree(char_dir, ignore_errors=True)
    write(char_dir / "profile.json", json.dumps({
        "name": "探针", "avatar": "T", "gender": "female",
        "visual_anchor": {
            "role_tags": "1girl, solo", "body_tags": "petite",
            "appearance_tags": "black_hair, brown_eyes",
        },
    }, ensure_ascii=False))
    write(char_dir / "identity.md", "你叫探针，只用于运行时测试。")
    write(char_dir / "user.json", json.dumps({"gender": "male", "user_pet_name": "测试员"}, ensure_ascii=False))
    write(char_dir / "memory" / "state_snapshot.json", json.dumps({
        "version": 0,
        "initialized": True,
        "wardrobe": {
            "schema_version": 2,
            "items": {
                "top": {"slots": ["upper"], "category": "outerwear", "tags": ["white_shirt"]},
                "skirt": {"slots": ["lower"], "category": "outerwear", "tags": ["black_pleated_skirt"]},
                "socks": {"slots": ["legwear"], "category": "legwear", "tags": ["white_thighhighs"]},
                "shoes": {"slots": ["footwear"], "category": "footwear", "tags": ["black_mary_jane_shoes"]},
            },
            "layers": {"upper": ["top"], "lower": ["skirt"], "legwear": ["socks"], "footwear": ["shoes"], "accessories": []},
            "known_absent": [], "legacy_visible": [],
        },
        "scene": {"story_time": "evening", "location": "bedroom", "visual_environment": ["bedroom", "warm lighting"]},
    }, ensure_ascii=False, indent=2))
    write(char_dir / "memory" / "status.md", "# 探针的状态\n")
    write(char_dir / "memory" / "chat_history.json", json.dumps({"messages": []}))
    write(char_dir / "memory" / "long_term.md", "# 长期记忆\n\n- 动态长期记忆探针。\n")


async def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_capability_runtime_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            llm = FakeLLM([
                {"tool": "reply_publish", "arguments": {
                    "action": "她把黑色小皮鞋脱到床边，穿着白色长袜坐下。",
                    "speech": "现在可以看了吗？你刚才不是一直催我嘛，我已经照你说的坐好了，不过你得先答应我，不许故意笑话我，也不许拿这件事一直逗我。",
                    "soul_candidate": None,
                    "image_intent": True,
                }},
                {"tool": "world_project", "arguments": {
                    "expected_version": 0,
                    "wardrobe": {
                        "upper": [{"id": "top", "category": "outerwear", "tag": "white_shirt"}],
                        "lower": [{"id": "skirt", "category": "outerwear", "tag": "black_pleated_skirt"}],
                        "legwear": [{"id": "socks", "category": "legwear", "tag": "white_thighhighs"}],
                        "footwear": [],
                        "accessories": [],
                    },
                    "scene": None,
                }},
                {"tool": "image_direct", "arguments": {
                    "render_intent": "展示脱鞋后坐在床边的当前画面",
                    "camera": {"view": "foot_focus", "angle": "front_view", "pov": True},
                    "action": {"tags": ["sitting_on_bed", "looking_at_viewer"], "text": "extending socked feet toward the viewer"},
                }},
            ])
            sender = CapturingSender()
            comfy = FakeComfy()
            runtime = AgentRuntime(llm, comfy, sender)
            await runtime.handle_message("probe_session", CHARACTER, "把鞋脱了坐下给我看看")
            if bg_tasks.active_count:
                await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)

            types = [chunk.type for chunk in sender.chunks]
            assert types.index("reply") < types.index("state_update")
            assert types.index("reply") < types.index("image_status")
            state_ready_index = next(
                index for index, chunk in enumerate(sender.chunks)
                if chunk.type == "turn_stage"
                and json.loads(chunk.content or "{}").get("phase") == "state_ready"
            )
            directing_index = next(
                index for index, chunk in enumerate(sender.chunks)
                if chunk.type == "image_status" and chunk.content == "directing"
            )
            assert state_ready_index < directing_index
            assert len(llm.calls) == 3
            assert [call["returned_tool"] for call in llm.calls] == [
                "reply_publish", "world_project", "image_direct",
            ]
            first_request = json.dumps(llm.calls[0]["messages"], ensure_ascii=False)
            world_request = json.dumps(llm.calls[1]["messages"], ensure_ascii=False)
            director_request = json.dumps(llm.calls[2]["messages"], ensure_ascii=False)
            assert "动态长期记忆探针" in first_request
            assert "角色已经答应，并在 action 中实际展示" in first_request
            assert "如何导演这一帧" not in first_request
            assert "动态长期记忆探针" not in world_request
            assert "fixed_reply" in world_request
            assert "动态长期记忆探针" not in director_request
            assert "protected_visual_anchor" in director_request
            assert "如何导演这一帧" in director_request
            assert llm.calls[2]["kwargs"].get("max_tokens") == 2048
            assert "black_mary_jane_shoes" not in read_status(CHARACTER)
            assert comfy.prompts
            assert "black_mary_jane_shoes" not in comfy.prompts[-1]
            assert "bedroom" in comfy.prompts[-1]
            assert "warm lighting" in comfy.prompts[-1]
            history = read_chat_history(CHARACTER)
            assistant = next(item for item in history if item.get("role") == "assistant" and item.get("type") == "reply")
            assert assistant["action"].startswith("她把黑色小皮鞋脱到床边")
            assert assistant["speech"].startswith("现在可以看了吗？")
            assert any(chunk.type == "image" for chunk in sender.chunks)

            # An ordinary reply can establish a genuinely new scene outside
            # the explicit scene-transition endpoint. Once World confirms the
            # scene change, the runtime must not lose the image because Momo's
            # boolean decision was conservative.
            scene_llm = FakeLLM([
                {"tool": "reply_publish", "arguments": {
                    "action": "她推开阳台门走到栏杆边，停在城市灯火前。",
                    "speech": "出来吹吹风吧，今晚外面很安静。",
                    "soul_candidate": None,
                    "image_intent": False,
                }},
                {"tool": "world_project", "arguments": {
                    "expected_version": 1,
                    "wardrobe": None,
                    "scene": {
                        "story_time": "evening",
                        "location": "balcony",
                        "visual_environment": ["balcony", "city lights"],
                    },
                }},
                {"tool": "image_direct", "arguments": {
                    "render_intent": "展示角色来到阳台后的新舞台",
                    "camera": {"view": "wide_shot", "angle": "from_back", "pov": False},
                    "action": {"tags": ["standing", "looking_at_city"], "text": None},
                }},
            ])
            scene_sender = CapturingSender()
            scene_runtime = AgentRuntime(scene_llm, FakeComfy(), scene_sender)
            await scene_runtime.handle_message("probe_scene_session", CHARACTER, "我们去阳台看看")
            if bg_tasks.active_count:
                await asyncio.gather(*list(bg_tasks._tasks), return_exceptions=False)
            assert [call["returned_tool"] for call in scene_llm.calls] == [
                "reply_publish", "world_project", "image_direct",
            ]
            assert any(chunk.type == "image" for chunk in scene_sender.chunks)

            failure_sender = CapturingSender()
            failure_runtime = AgentRuntime(FakeLLM([]), FakeComfy(), failure_sender)
            failure_runtime.image_director = FailingImageDirector()
            turn_session_snapshot = json.loads(
                (root / "characters" / CHARACTER / "memory" / "state_snapshot.json").read_text(
                    encoding="utf-8"
                )
            )
            await failure_runtime._async_image_capability(
                "probe_session",
                CHARACTER,
                "她抬起脚，明确展示在你面前。",
                "看吧。",
                turn_session_snapshot,
            )
            assert turn_session_snapshot["initialized"] is True
            image_error = next(
                chunk for chunk in reversed(failure_sender.chunks)
                if chunk.type == "image_status" and chunk.content == "error"
            )
            assert image_error.message == "画面设计失败：模型没有返回完整的镜头参数，请重试。"
            print("runtime conversation probe: ok")
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
