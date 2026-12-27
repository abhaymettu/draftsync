"""Editor-owned session. The agent can request work, never accept a write."""

import asyncio
import contextlib
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

from .model import LINE_LIMIT, capture, check_inputs, line, reconcile
from .transport import Worker


class Editor:
    def __init__(self):
        self.replies = {}

    def send(self, **payload):
        sys.stdout.buffer.write(line(payload))
        sys.stdout.buffer.flush()

    async def request(self, op, **params):
        key = secrets.token_hex(12)
        future = self.replies[key] = asyncio.get_running_loop().create_future()
        try:
            self.send(id=key, op=op, **params)
            response = await asyncio.wait_for(future, 10)
            if "error" in response:
                raise ValueError(response["error"])
            return response
        finally:
            self.replies.pop(key, None)

    async def listen(self, session):
        reader = asyncio.StreamReader(limit=LINE_LIMIT)
        transport, _ = await asyncio.get_running_loop().connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reader), sys.stdin
        )
        try:
            while raw := await reader.readline():
                reply = json.loads(raw)
                if reply.get("op") == "accept":
                    session.start_accept(reply.get("token"))
                else:
                    future = self.replies.get(reply.get("id"))
                    if future is not None and not future.done():
                        future.set_result(reply)
        finally:
            transport.close()


class Session:
    def __init__(self, root, config, editor):
        self.root, self.config, self.editor = root, config, editor
        self.paths = check_inputs(config)
        self.worker = Worker(config)
        self.identity = secrets.token_hex(16)
        self.history = {}
        self.staged = None
        self.task = None
        self.accepting = None

    async def snapshot(self):
        snap = await capture(self.root, self.config, self.identity, self.editor.request)
        self.history[snap.revision] = snap
        if len(self.history) > 8:
            del self.history[next(iter(self.history))]
        return snap

    def lookup(self, revision):
        if revision not in self.history:
            raise ValueError("unknown or expired revision, request a fresh snapshot")
        return self.history[revision]

    async def dispatch(self, req):
        op = req["op"]
        if op == "status":
            return dict(
                active=self.worker.active,
                busy=bool(self.task or self.accepting),
                transfer=self.worker.transfer if self.worker.active else {},
            )
        if op == "cancel":
            if self.task:
                self.task.cancel()
                return dict(status="cancelling")
            return dict(status="idle")
        if self.task or self.accepting:
            raise ValueError("session busy")
        self.task = asyncio.current_task()
        try:
            return await self.perform(req)
        finally:
            self.task = None

    async def perform(self, req):
        op = req["op"]
        if op == "read":
            snap = self.lookup(req["revision"])
            path = req["path"]
            if path not in snap.files:
                raise ValueError("path is not shared in this revision")
            data = snap.files[path]
            try:
                text = data.decode() if data is not None else None
            except UnicodeDecodeError as exc:
                raise ValueError("read requires UTF-8 text") from exc
            return dict(revision=snap.revision, text=text)
        if op == "snapshot":
            snap = await self.snapshot()
            return dict(
                revision=snap.revision, manifest=snap.manifest, versions=snap.versions
            )
        if op == "run":
            snap = await self.snapshot()
            if req.get("revision") and req["revision"] != snap.revision:
                return dict(status="changed", observed=snap.revision)
            result = await self.worker.run(snap)
            return await self.classify(snap, result)
        if op == "propose":
            return await self.propose(req)
        raise ValueError("unsupported agent operation")

    async def classify(self, snap, result):
        observed = await self.snapshot()
        if observed.revision != snap.revision:
            status = "superseded"
        else:
            status = "passed" if result["exit"] == 0 else "failed"
        return dict(result, status=status, observed=observed.revision)

    async def propose(self, req):
        self.staged = None
        base = self.lookup(req["revision"])
        path = req["path"]
        if path not in base.versions:
            raise ValueError("proposals require an open text document")
        for _ in range(3):
            latest = await self.snapshot()
            if path not in latest.versions:
                return dict(status="closed", observed=latest.revision)
            merged = reconcile(base.files[path], latest.files[path], req["text"])
            if merged is None:
                return dict(
                    status="conflict", base=base.revision, observed=latest.revision
                )
            if latest.files[path] == merged.encode():
                return dict(status="unchanged", observed=latest.revision)
            candidate = latest.candidate(path, merged)
            result = await self.classify(latest, await self.worker.run(candidate))
            result.update(base=base.revision, against=latest.revision)
            if result["status"] == "superseded":
                continue
            if result["status"] == "passed":
                token = secrets.token_hex(16)
                self.staged = token, latest, path, merged
                self.editor.send(
                    event="proposal",
                    token=token,
                    path=path,
                    text=merged,
                    version=latest.versions[path],
                )
                result.update(status="staged", text=merged)
            return result
        return result

    def start_accept(self, token):
        if self.task or self.accepting:
            self.editor.send(event="error", error="session busy, retry after the run")
        else:
            self.accepting = asyncio.create_task(self.accept(token))

    async def accept(self, token):
        try:
            if not self.staged or token != self.staged[0]:
                raise ValueError("proposal expired")
            _, snap, path, text = self.staged
            self.staged = None
            if (await self.snapshot()).revision != snap.revision:
                raise ValueError("workspace changed, request another proposal")
            reply = await self.editor.request(
                "apply",
                paths=self.paths,
                versions=snap.versions,
                path=path,
                text=text,
                token=token,
            )
            if reply.get("applied") is not True:
                raise ValueError("editor declined application")
            self.editor.send(event="applied", path=path)
        except Exception as exc:
            self.editor.send(event="error", error=str(exc))
        finally:
            self.accepting = None

    async def serve(self, reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readline(), 10)
            if not raw:
                writer.close()
                return
            req = json.loads(raw)
            task = asyncio.create_task(self.dispatch(req))
            disconnect = asyncio.create_task(reader.read(1))
            try:
                await asyncio.wait(
                    [task, disconnect], return_when=asyncio.FIRST_COMPLETED
                )
                if not task.done():
                    task.cancel()
                result = await task
            finally:
                disconnect.cancel()
        except asyncio.CancelledError:
            result = dict(status="cancelled")
        except Exception as exc:
            result = dict(error=str(exc) or type(exc).__name__)
        try:
            writer.write(line(result))
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


async def host(filename):
    root = Path.cwd()
    path = Path(filename).resolve(strict=True)
    if path.is_relative_to(root):
        raise ValueError("choose a trusted config outside the workspace")
    config = json.loads(path.read_text(encoding="utf8"))
    editor = Editor()
    session = Session(root, config, editor)
    with tempfile.TemporaryDirectory(prefix="draftsync-", dir="/tmp") as folder:
        socket = f"{folder}/agent.sock"
        async with await asyncio.start_unix_server(
            session.serve, socket, limit=LINE_LIMIT
        ):
            editor.send(
                event="ready",
                editor=os.getenv("DRAFTSYNC_EDITOR", "stdio"),
                socket=socket,
            )
            try:
                await editor.listen(session)
            finally:
                for task in (session.task, session.accepting):
                    if task:
                        task.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await task
                await session.worker.close()
