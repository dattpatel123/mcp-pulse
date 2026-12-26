import argparse
import asyncio
import os
import sys

from proxy.store import Recorder
from proxy.transport import bridge, stdio


async def run(args):
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if bool(command) == bool(args.http or args.sse):
        sys.exit("Specify one of --http URL, --sse URL, or -- COMMAND")
    kind = "stdio" if command else "http" if args.http else "sse"
    async with Recorder(args.name or (os.path.basename(command[0]) if command else kind),
                        kind, args.intent) as rec:
        if command:
            return await stdio(rec, command)
        return await bridge(rec, kind, args.http or args.sse)


def main():
    parser = argparse.ArgumentParser(prog="mcp-pulse")
    sub = parser.add_subparsers(dest="action", required=True)
    wrap = sub.add_parser("wrap")
    group = wrap.add_mutually_exclusive_group()
    group.add_argument("--http")
    group.add_argument("--sse")
    wrap.add_argument("--name")
    wrap.add_argument("--intent", default="")
    wrap.add_argument("command", nargs=argparse.REMAINDER)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--seed", action="store_true")
    sub.add_parser("seed")
    args = parser.parse_args()
    if args.action == "wrap":
        sys.exit(asyncio.run(run(args)))
    if args.action == "seed" or args.seed:
        from scripts.seed_demo import seed
        asyncio.run(seed())
    if args.action == "serve":
        import uvicorn
        uvicorn.run("proxy.api:app", host=args.host, port=8765)


if __name__ == "__main__":
    main()
