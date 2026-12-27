import asyncio
import random
import tempfile
import unittest
from pathlib import Path

from draftsync.host import Session
from draftsync.model import Snapshot
from draftsync.transport import Disconnected
from draftsync.wire import encode, restore, size, unpack
from tests.test_session import Editor


class Delta(unittest.TestCase):
    def test_splices(self):
        rng = random.Random(42)
        previous = {}
        for i in range(200):
            data = previous.get("a") or b""
            l, r = sorted(rng.choices(range(len(data) + 1), k=2))
            files = {
                "a": data[:l] + rng.randbytes(i) + data[r:],
                "b": None if i % 3 else b"",
                "c": b"\0abc",
            }
            snap = Snapshot.create(files, {}, i)
            frame, _ = encode(snap, previous, {})
            self.assertEqual(size(frame[:4]), len(frame) - 4)
            meta, body = unpack(frame[4:])
            self.assertEqual(restore(meta, body, previous), (files, snap.manifest))
            with self.assertRaises(ValueError):
                restore(meta, body + b"extra", previous)
            with self.assertRaises(ValueError):
                unpack(frame[4:-1])
            previous = files

    def test_wrong_base(self):
        snap = Snapshot.create({"a": b"abc"}, {}, 1)
        frame, n = encode(snap, {"a": b"axc"}, {})
        self.assertEqual(n, 1)
        with self.assertRaisesRegex(ValueError, "manifest mismatch"):
            restore(*unpack(frame[4:]), {"a": b"zzz"})


class Remote(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = dict(
            share=["src", "data"],
            required=["src", "data"],
            command=[
                "python3",
                "-IS",
                "-c",
                "import time;time.sleep(.15);print(open('src').read()+open('data').read())",
            ],
        )
        self.editor = Editor()
        self.editor.edit("a\nb\nc\n")
        self.editor.buffers["data"] = dict(version="1", text="d\n")
        self.session = Session(self.root, self.config, self.editor)
        self.addAsyncCleanup(self.session.worker.close)

    async def cut(self, **params):
        job = asyncio.create_task(self.session.dispatch(dict(op="run", **params)))
        async with asyncio.timeout(10):
            while not self.session.worker.active:
                if job.done():
                    self.fail(str(job.result()))
                await asyncio.sleep(0.005)
        self.editor.edit("new")
        self.session.worker.proc.kill()
        return await job

    async def test_replay_off(self):
        with self.assertRaises(Disconnected):
            await self.cut()
        self.assertEqual(self.session.worker.previous, {})
        self.assertEqual(
            (await self.session.dispatch(dict(op="run")))["output"], "newd\n\n"
        )

    async def test_replay_pinned(self):
        self.config["reconnect"] = True
        base = await self.session.snapshot()
        result = await self.cut(revision=base.revision)
        self.assertEqual(result["status"], "changed")
        self.assertNotIn("exit", result)
        self.assertIsNone(self.session.worker.proc)

    async def test_replay_latest(self):
        self.config["reconnect"] = True
        result = await self.cut()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["output"], "newd\n\n")
        self.assertEqual(result["content_bytes"], 5)
        self.assertGreater(result["disconnected"]["request_bytes"], 0)

    async def test_multi(self):
        base = await self.session.snapshot()
        changes = [dict(path="src", text="A\nb\nc\n"), dict(path="data", text="D\n")]
        req = dict(op="propose", revision=base.revision, changes=changes)
        self.editor.edit("a\nb\nC\n")
        stage = await self.session.dispatch(req)
        self.assertEqual(stage["status"], "staged")
        self.assertEqual(stage["output"], "A\nb\nC\nD\n\n")
        self.assertIsNone(self.session.staged)
        self.editor.buffers["data"] = dict(version="2", text="other")
        result = await self.session.dispatch(req)
        self.assertEqual(result["paths"], ["data"])
        self.assertEqual(len(self.editor.events), 1)
        self.assertEqual(self.editor.buffers["src"]["text"], "a\nb\nC\n")
        for extra in [changes[0], dict(path=".env", text="oops")]:
            with self.assertRaises(ValueError):
                await self.session.dispatch(dict(req, changes=[*changes, extra]))

    async def test_excluded(self):
        self.config["exclude"] = ["data"]
        with self.assertRaisesRegex(ValueError, "excluded"):
            await self.session.snapshot()
        self.assertIsNone(self.session.worker.proc)
