"""ComfyUI transport and controlled workflow injection."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
import websockets

from .generation_settings import load_comfyui_base_url
from .workflow_adapter import WorkflowAdapter, load_workflow_adapter

logger = logging.getLogger(__name__)


def select_history_image(history: dict) -> Optional[dict]:
    """Prefer a persisted output, while supporting preview-only workflows."""
    candidates: list[dict] = []
    for node_output in (history.get("outputs") or {}).values():
        for image_info in node_output.get("images") or []:
            if not image_info.get("filename"):
                continue
            candidate = dict(image_info)
            candidate["subfolder"] = candidate.get("subfolder") or ""
            candidate["type"] = candidate.get("type") or "output"
            candidates.append(candidate)
    if not candidates:
        return None
    return min(candidates, key=lambda item: 0 if item["type"] == "output" else 1)


class ComfyUIService:
    """Own one HTTP client and one WebSocket-driven generation transport."""

    def __init__(self):
        self._client: Optional[httpx.AsyncClient] = None
        self._client_base_url: str | None = None
        self._base_url_override: str | None = None

    @property
    def base_url(self) -> str:
        return (self._base_url_override or load_comfyui_base_url()).rstrip("/")

    @base_url.setter
    def base_url(self, value: str) -> None:
        """Allow isolated transport probes to select a temporary endpoint."""
        self._base_url_override = str(value or "").strip() or None

    async def _get_client(self) -> httpx.AsyncClient:
        base_url = self.base_url
        if self._client is not None and not self._client.is_closed:
            if self._client_base_url != base_url:
                await self._client.aclose()
                self._client = None
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(base_url=base_url, timeout=120.0)
            self._client_base_url = base_url
        return self._client

    async def check_status(self) -> bool:
        try:
            response = await (await self._get_client()).get("/system_stats")
            return response.status_code == 200
        except Exception as exc:
            logger.debug("ComfyUI is unavailable: %s", exc)
            return False

    async def queue_prompt(self, workflow: dict, client_id: str | None = None) -> str:
        response = await (await self._get_client()).post(
            "/prompt",
            json={"prompt": workflow, "client_id": client_id or self.new_client_id()},
        )
        response.raise_for_status()
        return str(response.json()["prompt_id"])

    @staticmethod
    def new_client_id() -> str:
        return str(uuid.uuid4())

    async def submit_and_wait(
        self,
        workflow: dict,
        max_wait: float = 180.0,
    ) -> tuple[str, Optional[dict]]:
        """Open the socket first, submit with the same client id, then wait."""
        client_id = self.new_client_id()
        prompt_id: str | None = None
        try:
            async with websockets.connect(
                self._websocket_url(client_id),
                open_timeout=10.0,
                close_timeout=5.0,
                ping_interval=20.0,
            ) as websocket:
                prompt_id = await self.queue_prompt(workflow, client_id=client_id)
                history = await self._wait_for_socket_completion(websocket, prompt_id, max_wait)
                return prompt_id, history
        except Exception:
            # A transport error may occur after ComfyUI has completed. Perform
            # one final read only; never restore periodic history polling.
            if prompt_id is not None:
                history = await self.get_history(prompt_id)
                if history is not None:
                    return prompt_id, history
            raise

    async def get_history(self, prompt_id: str) -> Optional[dict]:
        try:
            response = await (await self._get_client()).get(f"/history/{prompt_id}")
            response.raise_for_status()
            return response.json().get(prompt_id)
        except Exception as exc:
            logger.error("Unable to read ComfyUI history for %s: %s", prompt_id, exc)
            return None

    async def get_image(
        self,
        filename: str,
        subfolder: str = "",
        folder_type: str = "output",
    ) -> bytes:
        response = await (await self._get_client()).get(
            "/view",
            params={"filename": filename, "subfolder": subfolder, "type": folder_type},
        )
        response.raise_for_status()
        return response.content

    def _websocket_url(self, client_id: str) -> str:
        parsed = urlsplit(self.base_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        path = f"{parsed.path.rstrip('/')}/ws" or "/ws"
        return urlunsplit((scheme, parsed.netloc, path, urlencode({"clientId": client_id}), ""))

    async def _wait_for_socket_completion(
        self,
        websocket,
        prompt_id: str,
        max_wait: float,
    ) -> Optional[dict]:
        try:
            async with asyncio.timeout(max_wait):
                while True:
                    raw_message = await websocket.recv()
                    if isinstance(raw_message, bytes):
                        continue
                    try:
                        message = json.loads(raw_message)
                    except json.JSONDecodeError:
                        continue
                    data = message.get("data") or {}
                    if data.get("prompt_id") != prompt_id:
                        continue
                    event_type = message.get("type")
                    if event_type == "execution_error":
                        error = (
                            data.get("exception_message")
                            or data.get("exception_type")
                            or "unknown error"
                        )
                        raise RuntimeError(f"ComfyUI execution failed: {error}")
                    if event_type == "execution_interrupted":
                        raise RuntimeError("ComfyUI execution interrupted")
                    if event_type == "executing" and data.get("node") is None:
                        return await self.get_history(prompt_id)
        except TimeoutError:
            logger.warning("ComfyUI task timed out: %s", prompt_id)
            return None

    def build_workflow(
        self,
        prompt: str,
        negative_prompt: str | None = None,
        workflow_name: str | None = None,
        seed: int = -1,
        width: int | None = None,
        height: int | None = None,
        workflow_dir: Path | str | None = None,
        steps: int | None = None,
        cfg: float | None = None,
        sampler: str | None = None,
        scheduler: str | None = None,
        filename_prefix: str | None = None,
    ) -> dict:
        """Inject a final prompt into one selected ComfyUI UI workflow."""
        if workflow_dir is None or not workflow_name:
            raise ValueError("workflow_dir and workflow_name are required")
        workflow_dir = Path(workflow_dir)
        if Path(workflow_name).name != workflow_name:
            raise ValueError("workflow_name must be a file in workflow_dir")
        workflow_path = workflow_dir / workflow_name
        if not workflow_path.exists():
            raise FileNotFoundError(f"ComfyUI workflow does not exist: {workflow_path}")

        workflow_data = json.loads(workflow_path.read_text(encoding="utf-8"))
        nodes = workflow_data.get("nodes") or []
        adapter = load_workflow_adapter(workflow_name)
        if adapter is not None:
            self._validate_adapter_nodes(adapter, nodes)

        links = {
            link[0]: [str(link[1]), link[2]]
            for link in workflow_data.get("links") or []
            if len(link) >= 6
        }
        prompt_data: dict[str, dict] = {}
        for node in nodes:
            node_id = str(node["id"])
            class_type = str(node["type"])
            widgets = list(node.get("widgets_values") or [])
            node_data = {"inputs": {}, "class_type": class_type}

            widget_map: dict[str, object] = {}
            widget_index = 0
            for input_spec in node.get("inputs") or []:
                if input_spec.get("link") is None and "widget" in input_spec:
                    if widget_index < len(widgets):
                        widget_map[input_spec["widget"]["name"]] = widgets[widget_index]
                    widget_index += 1

            for input_spec in node.get("inputs") or []:
                input_name = input_spec["name"]
                link_id = input_spec.get("link")
                if link_id is not None and link_id in links:
                    node_data["inputs"][input_name] = links[link_id]
                elif "widget" in input_spec:
                    widget_name = input_spec["widget"]["name"]
                    if widget_name in widget_map:
                        node_data["inputs"][input_name] = widget_map[widget_name]

            if class_type == "KSampler":
                self._configure_sampler(
                    node_data["inputs"],
                    widgets,
                    managed=adapter is None or node_id in adapter.sampler_nodes,
                    seed=seed,
                    steps=steps,
                    cfg=cfg,
                    sampler=sampler,
                    scheduler=scheduler,
                )
            elif class_type == "EmptyLatentImage":
                if adapter is None or node_id in adapter.latent_size_nodes:
                    if width is not None:
                        node_data["inputs"]["width"] = width
                    if height is not None:
                        node_data["inputs"]["height"] = height
            elif class_type == "SaveImage":
                if adapter is None or node_id in adapter.save_image_nodes:
                    node_data["inputs"]["filename_prefix"] = filename_prefix or "image"
            elif class_type == "CLIPTextEncode":
                if adapter is not None:
                    if node_id in adapter.positive_prompt_nodes:
                        node_data["inputs"]["text"] = prompt
                    elif node_id in adapter.negative_prompt_nodes and negative_prompt is not None:
                        node_data["inputs"]["text"] = negative_prompt
                elif self._is_negative_prompt_node(node):
                    if negative_prompt is not None:
                        node_data["inputs"]["text"] = negative_prompt
                else:
                    node_data["inputs"]["text"] = prompt

            prompt_data[node_id] = node_data
        return prompt_data

    @staticmethod
    def _configure_sampler(
        inputs: dict,
        widgets: list,
        *,
        managed: bool,
        seed: int,
        steps: int | None,
        cfg: float | None,
        sampler: str | None,
        scheduler: str | None,
    ) -> None:
        has_seed_control = (
            len(widgets) >= 7
            and isinstance(widgets[1], str)
            and widgets[1] in {"fixed", "increment", "decrement", "randomize"}
        )
        indexes = {
            "seed": 0,
            "steps": 2 if has_seed_control else 1,
            "cfg": 3 if has_seed_control else 2,
            "sampler_name": 4 if has_seed_control else 3,
            "scheduler": 5 if has_seed_control else 4,
            "denoise": 6 if has_seed_control else 5,
        }
        for name, index in indexes.items():
            if index < len(widgets):
                inputs[name] = widgets[index]
        if not managed:
            return
        inputs["seed"] = seed if seed >= 0 else random.randint(0, 2**31 - 1)
        if steps is not None:
            inputs["steps"] = steps
        if cfg is not None:
            inputs["cfg"] = cfg
        if sampler is not None:
            inputs["sampler_name"] = sampler
        if scheduler is not None:
            inputs["scheduler"] = scheduler

    @staticmethod
    def _is_negative_prompt_node(node: dict) -> bool:
        title = str(node.get("title") or "").lower()
        return any(token in title for token in ("negative", "neg", "负面", "反向"))

    @staticmethod
    def _validate_adapter_nodes(adapter: WorkflowAdapter, nodes: list[dict]) -> None:
        by_id = {str(node.get("id")): node for node in nodes}

        def validate(
            node_ids: tuple[str, ...],
            label: str,
            required_inputs: set[str],
            expected_type: str | None = None,
        ) -> None:
            for node_id in node_ids:
                node = by_id.get(node_id)
                if node is None:
                    raise ValueError(f"Workflow adapter {label} node is missing: {node_id}")
                if expected_type and node.get("type") != expected_type:
                    raise ValueError(f"Workflow adapter {label} node has wrong type: {node_id}")
                input_names = {item.get("name") for item in node.get("inputs") or []}
                if not required_inputs.issubset(input_names):
                    raise ValueError(f"Workflow adapter {label} node lacks required inputs: {node_id}")

        validate(adapter.positive_prompt_nodes, "positive", {"text"}, "CLIPTextEncode")
        validate(adapter.negative_prompt_nodes, "negative", {"text"}, "CLIPTextEncode")
        validate(
            adapter.sampler_nodes,
            "sampler",
            {"seed", "steps", "cfg", "sampler_name", "scheduler"},
            "KSampler",
        )
        validate(adapter.latent_size_nodes, "latent", {"width", "height"})
        validate(adapter.save_image_nodes, "save", {"filename_prefix"}, "SaveImage")

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()


comfyui_service = ComfyUIService()
