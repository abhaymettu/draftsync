"""Single-flight, session-scoped worker transport. Cancellation drains to a barrier."""

import asyncio
import base64
import json
from pathlib import Path
import re
import sys

from .model import LINE_LIMIT, line


class Worker:
    def __init__(self, config):
        self.config = config
        remote = config.get("ssh")
        if remote is not None:
            if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_@.:-]*", remote):
                raise ValueError("expected an SSH host alias")
            self.command = [
                "ssh",
                "-T",
                "-oBatchMode=yes",
                "-oClearAllForwardings=yes",
                remote,
                "draftsync worker",
            ]
        else:
            self.command = [sys.executable, "-m", "draftsync", "worker"]
        self.proc = None
        self.known = set()
        self.active = None
        self.lock = asyncio.Lock()
        self.transfer = {}

    async def close(self):
        proc, self.proc = self.proc, None
        self.known.clear()
        self.active = None
        if proc:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                proc.kill()
                await proc.wait()

    async def receive(self):
        raw = await self.proc.stdout.readline()
        if not raw:
            raise RuntimeError("worker disconnected")
        result = json.loads(raw)
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    async def run(self, snap):
        async with self.lock:
            self.transfer = {}
            try:
                timeout = int(self.config.get("timeout", 120))
                async with asyncio.timeout(timeout + 15):
                    if self.proc is None:
                        self.proc = await asyncio.create_subprocess_exec(
                            *self.command,
                            cwd=Path(__file__).resolve().parent.parent,
                            stdin=asyncio.subprocess.PIPE,
                            stdout=asyncio.subprocess.PIPE,
                            limit=LINE_LIMIT,
                        )
                    blobs = {
                        snap.manifest[p]: data
                        for p, data in snap.files.items()
                        if data is not None and snap.manifest[p] not in self.known
                    }
                    raw = line(
                        dict(
                            revision=snap.revision,
                            manifest=snap.manifest,
                            blobs={
                                k: base64.b64encode(v).decode()
                                for k, v in blobs.items()
                            },
                            command=self.config["command"],
                            timeout=timeout,
                            go_root=self.config.get("go_root"),
                        )
                    )
                    self.proc.stdin.write(raw)
                    await self.proc.stdin.drain()
                    started = await self.receive()
                    if started.get("started") != snap.revision:
                        raise RuntimeError("worker started wrong revision")
                    self.active = snap.revision
                    self.known = set(started["known"])
                    self.transfer = dict(
                        content_bytes=sum(map(len, blobs.values())),
                        request_bytes=len(raw),
                    )
                    try:
                        result = await self.receive()
                    except asyncio.CancelledError:
                        # The result may already be in flight. Consume through a unique
                        # barrier before letting another job reuse this channel.
                        import secrets

                        marker = secrets.token_hex(16)
                        async with asyncio.timeout(3):
                            self.proc.stdin.write(line({"cancel": marker}))
                            await self.proc.stdin.drain()
                            while (await self.receive()).get("cancelled") != marker:
                                pass
                        self.active = None
                        raise
                    if (
                        result["revision"] != snap.revision
                        or result["manifest"] != snap.manifest
                    ):
                        raise RuntimeError("wrong revision or materialized inputs")
                    return dict(result, **self.transfer)
            except asyncio.CancelledError:
                if self.active is not None or not self.transfer:
                    await self.close()
                raise
            except BaseException:
                await self.close()
                raise
            finally:
                self.active = None
