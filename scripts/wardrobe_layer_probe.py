"""Offline probe for the World wardrobe reducer and migration boundary."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.state import _read_section_tags
from backend.core.wardrobe import (
    reduce_wardrobe,
    wardrobe_agent_view,
    wardrobe_all_tags,
    wardrobe_from_tags,
    wardrobe_visible_prompt_tags,
    wardrobe_visible_tags,
)


def main():
    # Old flat status is converted once at the user-data read boundary.
    corrupted_projection = """# 测试状态
## 穿着
- 上身：上身：light blue pajamas、下身：light blue pajamas
- 下身：上身：上身：light blue pajamas、下身：light blue pajamas
- 腿部：无
- 鞋子：barefoot
- 配饰：配饰：silver heart necklace、black bell collar

## 场景细节
- bedroom
"""
    assert _read_section_tags(corrupted_projection, "穿着") == [
        "light_blue_pajamas", "barefoot", "silver_heart_necklace", "black_bell_collar",
    ]

    wardrobe = wardrobe_from_tags([
        "white_bra", "white_blouse", "white_panties", "pleated_skirt",
        "black_stockings", "black_high_heels", "silver_necklace",
    ])
    view = wardrobe_agent_view(wardrobe)
    assert [item["category"] for item in view["slots"]["upper"]] == ["underwear", "outerwear"]
    assert wardrobe_visible_prompt_tags(wardrobe) == [
        "white blouse", "pleated skirt", "black stockings", "black high heels", "silver necklace",
    ]

    wardrobe = reduce_wardrobe(wardrobe, [{
        "domain": "wardrobe", "operation": "remove", "slot": "footwear", "target": "outermost",
    }])
    assert "black_high_heels" not in wardrobe_all_tags(wardrobe)
    assert "black_stockings" in wardrobe_visible_tags(wardrobe)
    assert "barefoot" not in wardrobe_visible_tags(wardrobe)

    wardrobe = reduce_wardrobe(wardrobe, [{
        "domain": "wardrobe", "operation": "remove", "slot": "legwear", "target": "outermost",
    }])
    assert "barefoot" in wardrobe_visible_tags(wardrobe)

    wardrobe = reduce_wardrobe(wardrobe, [{
        "domain": "wardrobe", "operation": "remove", "slot": "lower", "target": "outermost",
    }])
    assert "white_panties" in wardrobe_visible_tags(wardrobe)
    wardrobe = reduce_wardrobe(wardrobe, [{
        "domain": "wardrobe", "operation": "remove", "slot": "lower", "target": "outermost",
    }])
    assert "bottomless" in wardrobe_visible_tags(wardrobe)

    one_piece = reduce_wardrobe(wardrobe_from_tags([]), [{
        "domain": "wardrobe",
        "operation": "wear",
        "garment": {"id": "dress_1", "slots": ["upper", "lower"], "tags": ["red_evening_dress"]},
    }])
    assert one_piece["layers"]["upper"] == ["dress_1"]
    one_piece = reduce_wardrobe(one_piece, [{
        "domain": "wardrobe", "operation": "remove", "item_id": "dress_1",
    }])
    assert wardrobe_visible_tags(one_piece) == ["completely_nude"]

    replaced = reduce_wardrobe(wardrobe, [{
        "domain": "wardrobe",
        "operation": "replace",
        "garments": [
            {"id": "blouse", "slots": ["upper"], "tags": ["white", "silk", "blouse"]},
            {"id": "pants", "slots": ["lower"], "tags": ["black_trousers"]},
        ],
    }])
    assert replaced["items"]["blouse"]["tags"] == ["white_silk_blouse"]
    assert wardrobe_visible_prompt_tags(replaced) == ["white silk blouse", "black trousers", "barefoot"]

    unknown = wardrobe_from_tags(["original_fantasy_attire"])
    assert wardrobe_visible_tags(unknown) == ["original_fantasy_attire"]
    print("wardrobe layer probe: ok")


if __name__ == "__main__":
    main()
