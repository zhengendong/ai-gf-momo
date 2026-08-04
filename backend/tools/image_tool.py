"""
ImageTool
角色生图工具：负责 prompt 组装、ComfyUI 调用、图片保存和历史记录。
"""

import logging
from pathlib import Path
from typing import Optional

from ..config import settings
from ..services.prompt_builder import build_image_prompt
from ..services.generation_settings import load_generation_settings
from ..services.comfyui import select_history_image
from ..core.image_job import ImageJob

logger = logging.getLogger(__name__)


class ImageTool:
    """角色生图工具。"""

    def __init__(self, comfyui_service):
        self.comfyui = comfyui_service

    def build_job_workflow(self, job: ImageJob) -> tuple[dict, str]:
        """Build from a frozen job without consulting mutable runtime state."""
        final_prompt = build_image_prompt(
            job.character,
            reply=job.reply,
            state_snapshot=job.state_snapshot,
            shot=job.shot,
        )
        profile = load_generation_settings()
        workflow = self.comfyui.build_workflow(
            prompt=final_prompt,
            negative_prompt=profile.negative_prompt,
            workflow_name=profile.workflow,
            workflow_dir=profile.workflow_dir,
            width=profile.width,
            height=profile.height,
            steps=profile.steps,
            cfg=profile.cfg,
            sampler=profile.sampler,
            scheduler=profile.scheduler,
            filename_prefix=job.character,
        )
        return workflow, final_prompt

    async def save_from_history(self, history: dict, character: str) -> Optional[str]:
        """下载 ComfyUI 最终输出，兼容仅含 PreviewImage 的工作流。"""
        image_info = select_history_image(history)
        if image_info:
            filename = image_info["filename"]
            subfolder = image_info["subfolder"]
            folder_type = image_info["type"]

            image_data = await self.comfyui.get_image(filename, subfolder, folder_type)
            save_dir = settings.get_images_dir(character)
            save_dir.mkdir(parents=True, exist_ok=True)
            save_path = save_dir / filename
            save_path.write_bytes(image_data)
            logger.info(f"图片已保存: {save_path}")
            return str(save_path)

        logger.error("ComfyUI history 中未找到图片输出")
        return None

    def add_history(
        self,
        character: str,
        prompt: str,
        image_url: str,
        image_path: str,
        metadata: dict | None = None,
    ):
        """记录到角色图片历史。"""
        from ..api.image import _add_history

        _add_history(
            prompt,
            image_url,
            image_path,
            character=character,
            metadata=metadata,
        )
