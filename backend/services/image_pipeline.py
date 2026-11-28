"""Execute frozen ImageJobs and publish their results."""

import asyncio
import logging
from pathlib import Path

from ..core.image_job import ImageJob
from ..models.schemas import StreamChunk
from ..tools.image_tool import ImageTool

logger = logging.getLogger(__name__)


class ImagePipeline:
    """A passive ComfyUI executor with no dialogue or workflow authority."""

    def __init__(self, comfyui_service, ws_manager):
        self.comfyui = comfyui_service
        self.manager = ws_manager
        self.tool = ImageTool(comfyui_service)

    async def generate_job(self, session_id: str, job: ImageJob) -> None:
        character = job.character
        stage = "workflow_build"
        try:
            await self._push(session_id, StreamChunk(type="image_status", content="generating"), character)
            await self._push(session_id, StreamChunk(type="status_update", content="正在准备生成..."), character)
            workflow, prompt_used = self.tool.build_job_workflow(job)

            stage = "comfyui_submit"
            await self._push(session_id, StreamChunk(type="status_update", content="正在提交任务..."), character)
            await self._push(session_id, StreamChunk(type="status_update", content="正在生成图片..."), character)
            _, history = await self.comfyui.submit_and_wait(workflow)
            if not history:
                await self._generation_error(session_id, character, "生成超时")
                return

            stage = "image_save"
            await self._push(session_id, StreamChunk(type="status_update", content="正在保存图片..."), character)
            image_path = await self.tool.save_from_history(history, character)
            if not image_path:
                await self._generation_error(session_id, character, "未找到生成图片")
                return

            url = f"/static/{character}/images/{Path(image_path).name}"
            await self._push(session_id, StreamChunk(type="image", url=url, content=""), character)
            try:
                from ..core.chat_history import append_chat_message

                await asyncio.to_thread(
                    append_chat_message,
                    character,
                    {
                        "role": "assistant",
                        "type": "image",
                        "imageUrl": url,
                        "content": "",
                        "completed": True,
                        "turn_id": job.turn_id,
                    },
                )
            except Exception as exc:
                logger.warning("Failed to write image history for %s: %s", character, exc)

            await asyncio.to_thread(
                self.tool.add_history,
                character,
                prompt_used,
                url,
                image_path,
                metadata={
                    "job_id": job.job_id,
                    "turn_id": job.turn_id,
                    "state_version": job.state_snapshot.get("version"),
                    "render_intent": job.render_intent,
                    "shot": job.shot,
                },
            )
            await self._push(session_id, StreamChunk(type="status_update", content="照片已生成 ✓"), character)
        except Exception as exc:
            logger.error(
                "Image generation failed for %s at stage=%s: %s",
                character,
                stage,
                exc,
                exc_info=True,
            )
            safe_message = {
                "workflow_build": "工作流准备失败，请检查当前生图配置。",
                "comfyui_submit": "图片服务生成失败，请检查 ComfyUI 状态后重试。",
                "image_save": "图片已生成，但保存结果失败。",
            }.get(stage, "图片生成失败，请重试。")
            await self._generation_error(session_id, character, safe_message)

    async def _generation_error(self, session_id: str, character: str, message: str) -> None:
        await self._push(
            session_id,
            StreamChunk(type="image_status", content="error", message=message),
            character,
        )
        await self._push(session_id, StreamChunk(type="status_update", content=message), character)

    async def _push(self, session_id: str, chunk: StreamChunk, character: str) -> None:
        await self.manager.send_chunk(session_id, chunk, character=character)
