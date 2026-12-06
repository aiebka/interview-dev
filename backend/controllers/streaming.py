"""Answer fragments as NDJSON: `{"delta": ...}` lines, then `{"done": ...}` or `{"error": ...}`."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from services.chat import ChatServiceError

# Keep proxies (Next.js, nginx) from buffering or compressing the stream.
HEADERS = {'Cache-Control': 'no-store, no-transform', 'X-Accel-Buffering': 'no'}


def _line(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False) + '\n'


async def ndjson_stream(
    fragments: AsyncIterator[str], finish: Callable[[str], Awaitable[BaseModel]]
) -> StreamingResponse:
    """Stream `fragments`, then `finish(whole text)` — the body of the non-streaming endpoint.

    The first fragment is awaited before the response starts, so a failure that happens before
    any answer is still a regular HTTP error. A later failure becomes an `error` line.
    """
    first = await anext(fragments, None)

    async def lines() -> AsyncIterator[str]:
        text = first or ''
        try:
            if first is not None:
                yield _line({'delta': first})
                async for fragment in fragments:
                    text += fragment
                    yield _line({'delta': fragment})
            done = await finish(text)
            yield _line({'done': done.model_dump(mode='json')})
        except ChatServiceError as exc:
            yield _line({'error': {'detail': exc.message, 'code': exc.code}})

    return StreamingResponse(lines(), media_type='application/x-ndjson', headers=HEADERS)
