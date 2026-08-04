"""Track process-local background tasks and shut them down cleanly."""

import asyncio
import logging

logger = logging.getLogger(__name__)


class BackgroundTasks:
    def __init__(self):
        self._tasks: set[asyncio.Task] = set()
        self._task_characters: dict[asyncio.Task, str] = {}

    def schedule(self, coro, *, character: str | None = None) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        if character:
            self._task_characters[task] = character
        task.add_done_callback(self._on_done)
        return task

    def _on_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        self._task_characters.pop(task, None)
        if task.cancelled():
            return
        exception = task.exception()
        if exception:
            logger.error("Background task failed: %s", exception, exc_info=exception)

    async def shutdown(self) -> None:
        if not self._tasks:
            return
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self._task_characters.clear()

    async def wait_for_character(self, character: str) -> None:
        """Wait until every tracked background write for one character finishes."""
        while True:
            tasks = [
                task
                for task, task_character in self._task_characters.items()
                if task_character == character and not task.done()
            ]
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    @property
    def active_count(self) -> int:
        return len(self._tasks)


bg_tasks = BackgroundTasks()
