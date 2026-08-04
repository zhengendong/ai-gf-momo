"""Verify settings saves become visible without touching real character data."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.api import routes
from backend.api.ws import runtime
from backend.config import settings
from backend.core.characters import create_character


def main() -> None:
    original_base = settings.base_dir
    with tempfile.TemporaryDirectory(prefix="ai_gf_settings_sync_") as temp:
        settings.base_dir = Path(temp)
        try:
            (settings.base_dir / "config").mkdir(parents=True, exist_ok=True)
            settings.agent_file.write_text("你是{name}。", encoding="utf-8")

            character = "settings_sync_probe"
            old_identity = "# 旧身份标记"
            new_identity = "# 新身份标记"
            create_character(character, {"name": "同步探针", "identity": old_identity})

            runtime.reload_system_prompt(character)
            first_prompt = runtime.momo_agent.system_prompt(character)
            assert old_identity in first_prompt

            result = asyncio.run(
                routes.update_char_identity(character, routes.TextUpdate(content=new_identity))
            )
            assert result == {"status": "ok"}
            second_prompt = runtime.momo_agent.system_prompt(character)
            assert new_identity in second_prompt
            assert old_identity not in second_prompt

            profile_result = asyncio.run(
                routes.update_char_profile(
                    character,
                    routes.ProfileUpdate(
                        name="同步后的名称",
                        initial_scene={
                            "concept": "雨后的车站",
                            "opening_mode": "character_first",
                            "revision": 1,
                        },
                    ),
                )
            )
            assert profile_result["status"] == "ok"
            assert profile_result["profile"]["name"] == "同步后的名称"
            assert profile_result["profile"]["initial_scene"]["concept"] == "雨后的车站"
            assert profile_result["profile"]["initial_scene"]["revision"] == 2

            missing = "missing_character"
            try:
                asyncio.run(
                    routes.update_char_identity(missing, routes.TextUpdate(content="不应写入"))
                )
                raise AssertionError("missing character identity update should fail")
            except routes.HTTPException as exc:
                assert exc.status_code == 404
            assert not settings.get_character_dir(missing).exists()

            print("settings sync probe: ok")
        finally:
            runtime.reload_system_prompt()
            settings.base_dir = original_base


if __name__ == "__main__":
    main()
