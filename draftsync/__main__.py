"""CLI for both sides of a Draftsync connection."""

import argparse
import asyncio
import json
import os
import socket
import sys

from .model import LINE_LIMIT, line


def call(address, request):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.connect(address)
        conn.sendall(line(request))
        with conn.makefile("rb") as data:
            reply = data.readline(LINE_LIMIT)
            if not reply:
                raise RuntimeError("session closed")
            return json.loads(reply)


def main():
    parser = argparse.ArgumentParser(prog="draftsync")
    parser.add_argument("--socket", default=os.getenv("DRAFTSYNC_SOCKET"))
    commands = parser.add_subparsers(dest="op", required=True)
    commands.add_parser("host", help="editor bridge over stdio").add_argument("config")
    commands.add_parser(
        "worker", help="isolated Linux execution over stdio"
    ).add_argument("--protocol", choices=["2"], default="2")
    for name in ("snapshot", "status", "cancel"):
        commands.add_parser(name)
    commands.add_parser("run").add_argument("--revision")
    commands.add_parser(
        "patch", help="test a JSON list of replacements from stdin"
    ).add_argument("revision")
    for name in ("read", "propose"):
        sub = commands.add_parser(
            name,
            help="use a captured path"
            + (" (replacement on stdin)" if name == "propose" else ""),
        )
        sub.add_argument("revision")
        sub.add_argument("path")
    args = parser.parse_args()
    try:
        if args.op == "worker":
            from .worker import worker

            worker()
        elif args.op == "host":
            from .host import host

            asyncio.run(host(args.config))
        else:
            if not args.socket:
                parser.error("set DRAFTSYNC_SOCKET or pass --socket from the editor")
            address = args.socket
            del args.socket
            if args.op == "patch":
                args.op = "propose"
                args.changes = json.load(sys.stdin)
            elif args.op == "propose":
                args.text = sys.stdin.buffer.read().decode()
            result = call(address, vars(args))
            sys.stdout.buffer.write(line(result))
            if "error" in result:
                return 2
            if result.get("status") in (
                "failed",
                "superseded",
                "cancelled",
                "conflict",
                "closed",
                "changed",
            ):
                return 1
    except Exception as exc:
        parser.exit(2, f"draftsync: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
