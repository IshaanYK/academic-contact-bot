from __future__ import annotations

import asyncio
from contextvars import ContextVar
from typing import Any, Awaitable, Callable

EventCallback = Callable[[dict[str, Any]], Awaitable[None] | None]

_PIPELINE_EMITTER: ContextVar[EventCallback | None] = ContextVar("scholarscout_pipeline_emitter", default=None)


def set_pipeline_emitter(cb: EventCallback | None):
    return _PIPELINE_EMITTER.set(cb)


def reset_pipeline_emitter(token: Any) -> None:
    try:
        _PIPELINE_EMITTER.reset(token)
    except Exception:
        pass


async def emit_pipeline_event(event: dict[str, Any]) -> None:
    cb = _PIPELINE_EMITTER.get()
    if not cb:
        return
    try:
        res = cb(event)
        if asyncio.iscoroutine(res):
            await res
    except Exception:
        pass
