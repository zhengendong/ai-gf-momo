"""
后端最小闭环检查。

不调用 LLM，不真正生成图片；只验证应用导入、Runtime、ComfyUI 连通和生图 workflow 构建。
"""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


async def main():
    from backend.api.ws import runtime
    from backend.core.characters import get_active
    from backend.main import app
    from backend.services.comfyui import comfyui_service
    from backend.core.image_job import build_image_job
    from backend.core.wardrobe import empty_wardrobe
    from backend.tools.image_tool import ImageTool

    character = get_active()
    image_tool = ImageTool(comfyui_service)
    job = build_image_job(
        character,
        "smoke test",
        render_intent="验证新 ImageJob 到 ComfyUI workflow 的构建链路",
        shot={
            "camera": {"view": "medium_shot", "angle": "front_view", "pov": False},
            "action": {"tags": ["smile"], "text": None},
            "environment": "test room",
        },
        state_snapshot={
            "version": 0,
            "initialized": True,
            "wardrobe": empty_wardrobe(),
            "scene": {
                "story_time": "test time",
                "location": "test room",
                "visual_environment": ["plain test room"],
            },
        },
    )
    workflow, prompt = image_tool.build_job_workflow(job)
    comfyui_available = await comfyui_service.check_status()

    result = {
        "app": {"title": app.title, "version": app.version},
        "runtime": type(runtime).__name__,
        "active_character": character,
        "comfyui_available": comfyui_available,
        "workflow_nodes": len(workflow),
        "prompt_preview": prompt[:200],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
