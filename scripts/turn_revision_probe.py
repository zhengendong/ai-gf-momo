"""Probe latest-turn delete/regeneration transactions and rollback safety."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.core.background_tasks import bg_tasks
from backend.core.chat_history import append_chat_message, read_chat_archive, read_chat_history
from backend.core.runtime import AgentRuntime
from backend.core.state import capture_state_snapshot
from backend.core.memory_policy import load_runtime_state
from backend.core.turn_revisions import load_turn_checkpoint, record_managed_memory_state
from scripts.runtime_conversation_probe import (
    CHARACTER,
    CapturingSender,
    FakeComfy,
    FakeLLM,
    setup_temp_app,
)


def reply(action: str, speech: str) -> dict:
    return {
        "tool": "reply_publish",
        "arguments": {
            "reply": action + "\n\n" + speech,
            "soul_candidate": None,
        },
    }


def world(expected_version: int, location: str) -> dict:
    return {
        "tool": "world_project",
        "arguments": {
            "expected_version": expected_version,
            "wardrobe": None,
            "scene": {
                "story_time": "evening",
                "location": location,
                "visual_environment": [location, "warm lighting"],
            },
        },
    }


async def main() -> None:
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_turn_revision_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            config_path = root / "config" / "settings.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["image_generation"] = {"enabled": False}
            config["context"] = {
                "history_turns_before_compression": 20,
                "history_turns_to_keep": 10,
            }
            config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

            llm = FakeLLM([
                reply("她从床边起身走到窗前。", "我去窗边看看。"),
                world(0, "window side"),
            ])
            sender = CapturingSender()
            runtime = AgentRuntime(llm, FakeComfy(), sender)
            await runtime.handle_message("revision", CHARACTER, "去窗边看看")
            await bg_tasks.wait_for_character(CHARACTER)

            original_history = read_chat_history(CHARACTER, repair=False)
            assert len(original_history) == 2
            original_turn_id = original_history[-1]["turn_id"]
            assert original_turn_id and original_history[0]["turn_id"] == original_turn_id
            assert load_turn_checkpoint(CHARACTER)["turn_id"] == original_turn_id
            assert capture_state_snapshot(CHARACTER)["scene"]["location"] == "window side"
            context_chunk = next(chunk for chunk in sender.chunks if chunk.type == "context_usage")
            reply_chunk = next(chunk for chunk in sender.chunks if chunk.type == "reply")
            assert sender.chunks.index(context_chunk) < sender.chunks.index(reply_chunk)
            saved_usage = load_runtime_state(CHARACTER)["last_context_usage"]
            assert saved_usage["used_tokens"] > 0
            reconnect_sender = CapturingSender()
            reconnect_runtime = AgentRuntime(FakeLLM([]), FakeComfy(), reconnect_sender)
            await reconnect_runtime.push_current_state("reconnect", CHARACTER)
            assert any(chunk.type == "context_usage" for chunk in reconnect_sender.chunks)

            memory_dir = root / "characters" / CHARACTER / "memory"
            original_long_term = (memory_dir / "long_term.md").read_text(encoding="utf-8")
            (memory_dir / "long_term.md").write_text(
                original_long_term + "\n- 仅由旧回复形成的长期结论。\n",
                encoding="utf-8",
            )
            (memory_dir / "soul.md").write_text("旧回复形成的 Soul 变化。", encoding="utf-8")
            record_managed_memory_state(CHARACTER, "long_term.md")
            record_managed_memory_state(CHARACTER, "soul.md")
            from backend.api.image import _add_history, _load_history

            image_url = "/static/probe/images/owned.png"
            append_chat_message(CHARACTER, {
                "role": "assistant",
                "type": "image",
                "imageUrl": image_url,
                "content": "",
                "turn_id": original_turn_id,
            })
            _add_history(
                "prompt",
                image_url,
                str(root / "owned.png"),
                CHARACTER,
                metadata={"turn_id": original_turn_id},
            )

            # Successful regeneration replaces the pair from its pre-turn World.
            llm.replies.extend([
                reply("她留在床边，把枕头抱进怀里。", "我还是不去窗边了。"),
                world(0, "sofa corner"),
            ])
            await runtime.regenerate_latest_turn("revision", CHARACTER)
            await bg_tasks.wait_for_character(CHARACTER)
            regenerated = read_chat_history(CHARACTER, repair=False)
            assert len(regenerated) == 2
            assert regenerated[-1]["content"].endswith("\n\n我还是不去窗边了。")
            assert regenerated[-1]["turn_id"] != original_turn_id
            assert capture_state_snapshot(CHARACTER)["scene"]["location"] == "sofa corner"
            assert len(read_chat_archive(CHARACTER)) == 2
            assert (memory_dir / "long_term.md").read_text(encoding="utf-8") == original_long_term
            assert not (memory_dir / "soul.md").exists()
            assert _load_history(CHARACTER) == []
            assert not any(message.get("type") == "image" for message in regenerated)

            # A provider failure must reinstate the successful replacement.
            stable_history = list(regenerated)
            stable_world = capture_state_snapshot(CHARACTER)
            try:
                await runtime.regenerate_latest_turn("revision", CHARACTER)
            except RuntimeError:
                pass
            else:
                raise AssertionError("failed regeneration must propagate after rollback")
            await bg_tasks.wait_for_character(CHARACTER)
            assert read_chat_history(CHARACTER, repair=False) == stable_history
            assert capture_state_snapshot(CHARACTER) == stable_world
            assert read_chat_archive(CHARACTER) == stable_history

            # Explicit deletion removes the active pair and restores pre-turn World.
            await runtime.delete_latest_turn("revision", CHARACTER)
            assert read_chat_history(CHARACTER, repair=False) == []
            assert read_chat_archive(CHARACTER) == []
            assert capture_state_snapshot(CHARACTER)["scene"]["location"] == "bedroom"
            assert load_turn_checkpoint(CHARACTER) is None
            print("turn revision probe: ok")
    finally:
        await bg_tasks.wait_for_character(CHARACTER)
        settings.base_dir = original_base


if __name__ == "__main__":
    asyncio.run(main())
