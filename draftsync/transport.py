"""Single-flight, session-scoped worker transport. Cancellation discards the channel."""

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
                    if (await self.receive()).get("started") != snap.revision:
                        raise RuntimeError("worker started wrong revision")
                    self.active = snap.revision
                    result = await self.receive()
                    if (
                        result["revision"] != snap.revision
                        or result["manifest"] != snap.manifest
                    ):
                        raise RuntimeError("wrong revision or materialized inputs")
                    self.known = set(snap.manifest.values())
                    return dict(
                        result,
                        content_bytes=sum(map(len, blobs.values())),
                        request_bytes=len(raw),
                    )
            except BaseException:
                await self.close()
                raise
            finally:
                self.active = None
