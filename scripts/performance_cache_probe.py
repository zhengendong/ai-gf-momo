"""Offline checks for archive vector backfill and reset cache invalidation."""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.core import memory_policy
from backend.core.chat_history import append_chat_pair


class FakeVectorStore:
    def __init__(self, directory: Path):
        self._persist_directory = directory
        self.batches: list[list[str]] = []
        self.cleanup_calls = 0

    def upsert(self, documents, metadatas, ids):
        self.batches.append(list(zip(ids, documents)))
        return True

    def query(self, text, top_k=5):
        return []

    def cleanup_old(self, **kwargs):
        self.cleanup_calls += 1
        return 0

def main():
    original_base = settings.base_dir
    with tempfile.TemporaryDirectory() as temp:
        settings.base_dir = Path(temp)
        try:
            config_path = settings.settings_file
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(json.dumps({
                "memory": {"vector_memory_enabled": True},
            }), encoding="utf-8")
            character = "probe"
            directory = settings.get_vector_dir(character)
            fake = FakeVectorStore(directory)
            memory_policy.clear_vector_store_cache(character)
            memory_policy._vector_stores[character] = fake
            assert memory_policy.vector_store(character) is fake

            append_chat_pair(character, "我喜欢蓝莓", "她点点头。" + "\n\n" + "我记住了蓝莓。")
            append_chat_pair(character, "我们在书店见面", "她站在书架前。" + "\n\n" + "我在这里等你。")
            first_plan = memory_policy.prepare_vector_backfill(character)
            assert first_plan is not None and len(first_plan.records) == 2
            assert memory_policy.apply_vector_backfill(first_plan)
            assert len(fake.batches) == 1 and len(fake.batches[0]) == 2
            assert fake.cleanup_calls == 1
            first_cursor = memory_policy.load_runtime_state(character)[
                "vector_indexed_through_fingerprint"
            ]
            assert memory_policy.prepare_vector_backfill(character) is None

            marker = directory / "existing-index.marker"
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("preserve", encoding="utf-8")
            from backend.api import routes
            updated = asyncio.run(routes.update_settings(routes.SettingsUpdate(memory={
                "vector_memory_enabled": False,
                "long_term_turns_per_refresh": 15,
                "soul_turns_per_refresh": 15,
            })))
            assert updated["memory"]["vector_memory_enabled"] is False
            append_chat_pair(character, "关闭后", "她仍然回应。" + "\n\n" + "这轮等待以后补录。")
            assert memory_policy.prepare_vector_backfill(character) is None
            assert memory_policy.load_runtime_state(character)[
                "vector_indexed_through_fingerprint"
            ] == first_cursor
            assert memory_policy.recall_vector_context(character, "你还记得我喜欢什么吗？") == ""
            assert character not in memory_policy._vector_stores
            assert marker.read_text(encoding="utf-8") == "preserve"

            updated = asyncio.run(routes.update_settings(routes.SettingsUpdate(memory={
                **updated["memory"],
                "vector_memory_enabled": True,
            })))
            assert updated["memory"]["vector_memory_enabled"] is True
            resumed = FakeVectorStore(directory)
            memory_policy._vector_stores[character] = resumed
            resumed_plan = memory_policy.prepare_vector_backfill(character)
            assert resumed_plan is not None and len(resumed_plan.records) == 1
            assert memory_policy.apply_vector_backfill(resumed_plan)
            assert len(resumed.batches) == 1 and len(resumed.batches[0]) == 1
            assert memory_policy.prepare_vector_backfill(character) is None
            memory_policy.clear_vector_store_cache(character)
            assert character not in memory_policy._vector_stores

            from backend.api import image
            from backend.core import characters

            reset_character = "record_reset_probe"
            characters.create_character(reset_character, {"name": reset_character})
            images_dir = settings.get_images_dir(reset_character)
            history_path = images_dir / "_history.json"
            history_path.write_text(
                json.dumps([{
                    "prompt": "old",
                    "image_url": "/static/record_reset_probe/images/old.png",
                    "image_path": str(images_dir / "old.png"),
                }]),
                encoding="utf-8",
            )
            (images_dir / "old.png").write_bytes(b"probe")
            assert len(image._load_history(reset_character)) == 1

            from backend.core.background_tasks import bg_tasks
            writer_finished = False

            async def pending_writer():
                nonlocal writer_finished
                await asyncio.sleep(0.02)
                writer_finished = True

            async def reset_with_pending_writer():
                bg_tasks.schedule(pending_writer(), character=reset_character)
                return await routes.reset_char_memory(reset_character)

            result = asyncio.run(reset_with_pending_writer())
            assert result["status"] == "ok"
            assert writer_finished
            response = type("Response", (), {"headers": {}})()
            payload = asyncio.run(image.get_generation_history(
                response,
                limit=100,
                character=reset_character,
            ))
            assert payload["total"] == 0
            assert not history_path.exists()
            assert response.headers["Cache-Control"] == "no-store"

            pagination_character = "gallery_pagination_probe"
            pagination_items = [{
                "prompt": f"prompt-{index}",
                "image_url": f"/static/{pagination_character}/images/{index}.png",
                "image_path": f"{index}.png",
            } for index in range(25)]
            pagination_path = image._history_path(pagination_character)
            pagination_path.parent.mkdir(parents=True, exist_ok=True)
            pagination_path.write_text(json.dumps(pagination_items), encoding="utf-8")
            image.invalidate_history_cache(pagination_character)
            page_payload = asyncio.run(image.get_generation_history(
                response,
                character=pagination_character,
                page=2,
                page_size=10,
            ))
            assert page_payload["total"] == 25
            assert page_payload["page"] == 2
            assert page_payload["pages"] == 3
            assert len(page_payload["items"]) == 10
            assert page_payload["items"][0]["prompt"] == "prompt-14"
            assert page_payload["items"][-1]["prompt"] == "prompt-5"
            print("performance cache probe: ok")
        finally:
            settings.base_dir = original_base
            memory_policy.clear_vector_store_cache()


if __name__ == "__main__":
    main()
