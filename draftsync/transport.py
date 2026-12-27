"""One in-flight revision. A disconnected worker never retains a usable base."""

import asyncio
import re
import secrets
import sys
from pathlib import Path

from .model import digest, line
from .wire import encode, pack, size, unpack


class Disconnected(ConnectionError):
    pass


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
                "-oConnectTimeout=10",
                "-oServerAliveInterval=5",
                "-oServerAliveCountMax=2",
                remote,
                "draftsync worker --protocol 2",
            ]
        else:
            self.command = [sys.executable, "-m", "draftsync", "worker"]
        self.proc = None
        self.previous = {}
        self.active = None
        self.lock = asyncio.Lock()
        self.transfer = {}

    async def close(self):
        proc, self.proc = self.proc, None
        self.previous = {}
        self.active = None
        if proc:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.communicate(), 2)
            except TimeoutError:
                if proc.returncode is None:
                    proc.kill()
                await proc.communicate()

    async def receive(self):
        read = self.proc.stdout.readexactly
        n = size(await read(4))
        result, payload = unpack(await read(n))
        self.transfer["response_bytes"] += n + 4
        if payload:
            raise ValueError("unexpected worker payload")
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    async def run(self, snap):
        async with self.lock:
            self.transfer = {}
            drained = False
            try:
                timeout = int(self.config.get("timeout", 120))
                async with asyncio.timeout(timeout + 15):
                    if self.proc is None:
                        self.proc = await asyncio.create_subprocess_exec(
                            *self.command,
                            cwd=Path(__file__).resolve().parent.parent,
                            stdin=asyncio.subprocess.PIPE,
                            stdout=asyncio.subprocess.PIPE,
                        )
                    raw, content = encode(
                        snap,
                        self.previous,
                        dict(
                            command=self.config["command"],
                            timeout=timeout,
                            go_root=self.config.get("go_root"),
                        ),
                    )
                    self.transfer = dict(
                        content_bytes=content, request_bytes=len(raw), response_bytes=0
                    )
                    self.proc.stdin.write(raw)
                    await self.proc.stdin.drain()
                    started = await self.receive()
                    if started.get("started") != snap.revision:
                        raise RuntimeError("worker started wrong revision")
                    self.active = snap.revision
                    self.previous = snap.files
                    try:
                        result = await self.receive()
                    except asyncio.CancelledError:
                        drained = await self.cancel()
                        raise
                    if result["revision"] != snap.revision or result.pop(
                        "tree"
                    ) != digest(line(snap.manifest)):
                        raise RuntimeError("wrong revision or materialized inputs")
                    return dict(result, manifest=snap.manifest, **self.transfer)
            except asyncio.CancelledError:
                if not drained:
                    await self.close()
                raise
            except (asyncio.IncompleteReadError, ConnectionError) as exc:
                await self.close()
                raise Disconnected("worker disconnected, result unknown") from exc
            except BaseException:
                await self.close()
                raise
            finally:
                self.active = None

    async def cancel(self):
        # Drain any late result through a unique barrier, or discard this session.

        marker = secrets.token_hex(16)
        try:
            async with asyncio.timeout(3):
                self.proc.stdin.write(pack({"cancel": marker}))
                await self.proc.stdin.drain()
                while (await self.receive()).get("cancelled") != marker:
                    pass
            self.active = None
            return True
        except Exception:
            return False
