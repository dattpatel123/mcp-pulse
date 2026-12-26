import asyncio
import sys
import time
import threading
from contextlib import asynccontextmanager


def stdin_reader():
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=128 << 20)

    # Use a separate file object so interpreter shutdown never waits on stdin's lock.
    import os
    source = os.fdopen(os.dup(0), "rb")

    def pump():
        with source:
            try:
                for line in source:
                    loop.call_soon_threadsafe(reader.feed_data, line)
                loop.call_soon_threadsafe(reader.feed_eof)
            except RuntimeError:
                pass
    threading.Thread(target=pump, daemon=True).start()
    return reader


async def stdio(rec, command):
    proc = await asyncio.create_subprocess_exec(*command, stdin=-1, stdout=-1, limit=128 << 20)
    client = stdin_reader()

    async def forward(reader, outbound):
        while raw := await reader.readline():
            tick, wall = time.perf_counter_ns(), time.time()
            if outbound:
                proc.stdin.write(raw)
            else:
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()
            elapsed = (time.perf_counter_ns()-tick)/1e6
            rec.observe(raw, outbound, tick, wall, elapsed)
            if outbound:
                await proc.stdin.drain()
        if outbound:
            proc.stdin.close()

    up = asyncio.create_task(forward(client, True))
    down = asyncio.create_task(forward(proc.stdout, False))
    try:
        done, _ = await asyncio.wait([up, down], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
        if down not in done:
            await asyncio.wait_for(down, 30)
        return await asyncio.wait_for(proc.wait(), 3)
    finally:
        up.cancel()
        down.cancel()
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                proc.kill()
                await proc.wait()


@asynccontextmanager
async def remote(kind, url):
    from mcp.client.sse import sse_client
    from mcp.client.streamable_http import streamablehttp_client
    transport = sse_client if kind == "sse" else streamablehttp_client
    async with transport(url) as streams:
        yield streams[:2]


async def bridge(rec, kind, url):
    import anyio
    from mcp.server.stdio import stdio_server

    async def relay(src, dst, outbound, group):
        async for envelope in src:
            if isinstance(envelope, Exception):
                raise envelope
            tick, wall = time.perf_counter_ns(), time.time()
            raw = envelope.message.model_dump_json(by_alias=True, exclude_none=True).encode() + b"\n"
            await dst.send(envelope)
            rec.observe(raw, outbound, tick, wall, (time.perf_counter_ns()-tick)/1e6)
        group.cancel_scope.cancel()

    async with stdio_server() as (cin, cout), remote(kind, url) as (rin, rout):
        async with anyio.create_task_group() as group:
            group.start_soon(relay, cin, rout, True, group)
            group.start_soon(relay, rin, cout, False, group)
