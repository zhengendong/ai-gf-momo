"""Offline probe for deterministic World operations and versioned receipts."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import settings
from backend.core.state import capture_state_snapshot, get_state_snapshot_path, read_status
from backend.core.world import WorldOperationError, apply_world_operations, inspect_world
from scripts.runtime_conversation_probe import CHARACTER, setup_temp_app


def main():
    original_base = settings.base_dir
    try:
        with tempfile.TemporaryDirectory(prefix="ai_gf_world_") as tmp:
            root = Path(tmp)
            setup_temp_app(root)
            before = inspect_world(CHARACTER)
            lower = before["wardrobe"]["slots"]["lower"]
            skirt = next(item for item in lower if "skirt" in " ".join(item["tags"]))
            receipt = apply_world_operations(
                CHARACTER,
                [{"op": "wardrobe.remove", "item_id": skirt["id"]}],
                expected_version=before["version"],
            )
            assert receipt.success and receipt.changed
            assert receipt.new_version == before["version"] + 1
            after = inspect_world(CHARACTER)
            assert all(item["id"] != skirt["id"] for item in after["wardrobe"]["slots"]["lower"])
            assert "black_pleated_skirt" not in read_status(CHARACTER)

            scene_receipt = apply_world_operations(
                CHARACTER,
                [{"op": "scene.set", "scene": {
                    "story_time": "late evening",
                    "location": "guest bedroom",
                    "visual_environment": ["cozy bedroom", "warm bedside lamp"],
                }}],
                expected_version=after["version"],
            )
            assert scene_receipt.observation["scene"]["location"] == "guest bedroom"
            assert scene_receipt.observation["scene"]["visual_environment"] == [
                "cozy bedroom", "warm bedside lamp",
            ]
            try:
                apply_world_operations(
                    CHARACTER,
                    [{"op": "scene.set", "scene": {
                        "story_time": "night",
                        "location": "guest bedroom",
                        "visual_environment": ["one", "two", "three", "four"],
                    }}],
                    expected_version=scene_receipt.new_version,
                )
            except WorldOperationError as exc:
                assert "at most three" in str(exc)
            else:
                raise AssertionError("World must reject oversized visual_environment")

            try:
                apply_world_operations(
                    CHARACTER,
                    [{"op": "scene.set", "scene": {
                        "story_time": "深夜",
                        "location": "客厅",
                        "visual_environment": ["窗外持续下雨", "warm floor lamp"],
                    }}],
                    expected_version=scene_receipt.new_version,
                )
            except WorldOperationError as exc:
                assert "English visual phrases" in str(exc)
            else:
                raise AssertionError("World must reject non-English visual_environment")

            try:
                apply_world_operations(
                    CHARACTER,
                    [{"op": "wardrobe.remove", "item_id": skirt["id"]}],
                    expected_version=before["version"],
                )
            except WorldOperationError as exc:
                assert "version conflict" in str(exc)
            else:
                raise AssertionError("stale World operations must be rejected")

            legacy_path = get_state_snapshot_path(CHARACTER)
            current = capture_state_snapshot(CHARACTER)
            legacy_value = {
                "version": current["version"],
                "initialized": True,
                "wardrobe": current["wardrobe"],
                "scene_tags": ["senior_home", "early_evening", "home_entryway", "warm_lighting"],
            }
            legacy_text = json.dumps(legacy_value, ensure_ascii=False, indent=2)
            legacy_path.write_text(legacy_text, encoding="utf-8")
            migrated = capture_state_snapshot(CHARACTER)
            assert migrated["scene"] == {
                "story_time": "early_evening",
                "location": "senior_home",
                "visual_environment": ["home_entryway", "warm_lighting"],
            }
            assert legacy_path.read_text(encoding="utf-8") == legacy_text

            print(json.dumps({
                "world tool probe": "ok",
                "receipt": receipt.to_dict(),
            }, ensure_ascii=False))
    finally:
        settings.base_dir = original_base


if __name__ == "__main__":
    main()
