"""Offline checks for queued vector persistence and reset cache invalidation."""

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


class FakeVectorStore:
    def __init__(self, directory: Path):
        self._persist_directory = directory
        self.batches: list[list[str]] = []
        self.cleanup_calls = 0

    def add(self, documents, metadatas, ids=None):
        self.batches.append(list(documents))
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
            character = "probe"
            directory = settings.get_vector_dir(character)
            fake = FakeVectorStore(directory)
            memory_policy.clear_vector_store_cache(character)
            memory_policy._vector_stores[character] = fake
            assert memory_policy.vector_store(character) is fake

            assert memory_policy.queue_vector_chat_pair(character, "我喜欢蓝莓", "我记住了蓝莓。")
            assert memory_policy.queue_vector_chat_pair(character, "我们在书店见面", "她在书架前等你。")
            recalled = memory_policy.recall_vector_context(character, "你还记得我喜欢什么吗？")
            assert "蓝莓" in recalled
            assert memory_policy.flush_pending_vector_writes(character) == 2
            assert len(fake.batches) == 1 and len(fake.batches[0]) == 2
            assert not memory_policy.has_pending_vector_writes(character)

            memory_policy._vector_cleanup_write_counts[character] = 49
            memory_policy.queue_vector_chat_pair(character, "第三条", "已记录")
            assert memory_policy.flush_pending_vector_writes(character) == 1
            assert fake.cleanup_calls == 1
            memory_policy.clear_vector_store_cache(character)
            assert character not in memory_policy._vector_stores

            from backend.api import image, routes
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
            print("performance cache probe: ok")
        finally:
            settings.base_dir = original_base
            memory_policy.clear_vector_store_cache()


if __name__ == "__main__":
    main()
