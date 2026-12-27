import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from draftsync.host import Session
from draftsync.model import read_disk, reconcile


class Editor:
    def __init__(self):
        self.buffers = {}
        self.events = []
        self.before_apply = None

    def edit(self, text):
        self.buffers["src"] = {
            "text": text,
            "version": str(int(self.buffers.get("src", {}).get("version", 0)) + 1),
        }

    async def request(self, op, **args):
        if op == "capture":
            return {"buffers": self.buffers.copy()}
        if self.before_apply:
            self.before_apply()
        if args["versions"]["src"] != self.buffers["src"]["version"]:
            return {"applied": False}
        self.edit(args["text"])
        return {"applied": True}

    def send(self, **event):
        self.events.append(event)


class Cases(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "src").write_text("on disk")
        (self.root / "fixture").write_text("data")
        self.editor = Editor()
        self.editor.edit("one\ntwo\nthree\n")
        self.config = {
            "share": ["src", "fixture", "gone"],
            "required": ["src", "fixture"],
            "command": [
                "python3",
                "-S",
                "-c",
                "print(open('src').read(),open('fixture').read())",
            ],
        }
        self.session = Session(self.root, self.config, self.editor)
        self.addAsyncCleanup(self.session.worker.close)

    async def run_job(self):
        return await self.session.dispatch({"op": "run"})

    async def test_inputs(self):
        snap = await self.session.snapshot()
        self.assertIsNone(snap.manifest["gone"])
        self.assertEqual((await self.run_job())["output"], "one\ntwo\nthree\n data\n")
        self.assertEqual((await self.run_job())["content_bytes"], 0)
        (self.root / "fixture").write_bytes(b"new")
        result = await self.run_job()
        self.assertEqual(result["content_bytes"], 3)
        self.assertNotEqual(snap.revision, result["revision"])
        (self.root / "fixture").unlink()
        with self.assertRaisesRegex(ValueError, "incomplete input"):
            await self.run_job()

    async def test_unshared(self):
        self.config["share"].remove("fixture")
        with self.assertRaisesRegex(ValueError, "not shared"):
            await self.run_job()
        self.assertIsNone(self.session.worker.proc)

    async def test_read_scope_and_encoding(self):
        (self.root / "fixture").write_bytes(b"\xff")
        snap = await self.session.snapshot()
        for path, message in [("private", "not shared"), ("fixture", "UTF-8")]:
            with self.assertRaisesRegex(ValueError, message):
                await self.session.dispatch(
                    {"op": "read", "path": path, "revision": snap.revision}
                )
        self.assertIsNone(self.session.worker.proc)

    async def test_restricted_children(self):
        other = self.root / "unshared"
        other.write_bytes(b"private")
        self.config["command"] = [
            "python3",
            "-S",
            "-c",
            f"""
import subprocess, pathlib
assert not pathlib.Path('unshared').exists()
assert subprocess.call(['cat',{str(other)!r}]) != 0
try:
    open('fixture','w')
except PermissionError:
    print('read-only')
""",
        ]
        result = await self.run_job()
        self.assertEqual(result["status"], "passed", result)
        self.assertIn("Permission denied", result["output"])
        self.assertIn("read-only", result["output"])
        self.assertNotIn("private", result["output"])

    async def test_cancel_and_delayed_result(self):
        self.config["command"] = ["python3", "-S", "-c", "import time; time.sleep(.25)"]
        for cancel in (True, False):
            task = asyncio.create_task(self.run_job())
            async with asyncio.timeout(5):
                while self.session.worker.active is None:
                    await asyncio.sleep(0.005)
            if cancel:
                await self.session.dispatch({"op": "cancel"})
                with self.assertRaises(asyncio.CancelledError):
                    await task
            else:
                self.editor.edit("one\ntwo\nthree\n")  # ABA
                result = await task
                self.assertEqual(result["status"], "superseded")
                self.assertNotEqual(result["observed"], result["revision"])

    async def test_reconcile(self):
        base = await self.session.snapshot()
        req = {
            "op": "propose",
            "revision": base.revision,
            "path": "src",
            "text": "ONE\ntwo\nthree\n",
        }
        self.editor.edit("one\ntwo\nTHREE\n")
        result = await self.session.dispatch(req)
        self.assertEqual(result["status"], "staged")
        self.assertEqual(result["output"], "ONE\ntwo\nTHREE\n data\n")
        self.editor.before_apply = lambda: self.editor.edit("after confirmation")
        await self.session.accept(self.editor.events[-1]["token"])
        self.assertEqual(self.editor.buffers["src"]["text"], "after confirmation")
        self.assertEqual(self.editor.events[-1]["event"], "error")
        self.assertEqual((await self.session.dispatch(req))["status"], "conflict")
        self.assertEqual((self.root / "src").read_text(), "on disk")

    async def test_retry_capture(self):
        seq = iter(range(10))

        async def unstable(op, paths):
            self.editor.edit(str(next(seq)))
            return {"buffers": self.editor.buffers.copy()}

        self.editor.request = unstable
        with self.assertRaisesRegex(ValueError, "changed during capture"):
            await self.session.snapshot()

    async def test_typing_during_candidate_validation(self):
        # A successful candidate can itself go stale while the check runs.
        self.config["command"] = [
            "python3",
            "-S",
            "-c",
            "import time; time.sleep(.2); print(open('src').read(), end='')",
        ]
        base = await self.session.snapshot()
        req = {
            "op": "propose",
            "revision": base.revision,
            "path": "src",
            "text": "ONE\ntwo\nthree\n",
        }
        for typing, expected in [
            ("one\ntwo\nTHREE\n", "staged"),
            ("unrelated first line\ntwo\nTHREE\n", "conflict"),
        ]:
            self.editor.events.clear()
            task = asyncio.create_task(self.session.dispatch(req))
            async with asyncio.timeout(5):
                while self.session.worker.active is None:
                    if task.done():
                        self.fail(str(task.result()))
                    await asyncio.sleep(0.005)
            initial = self.session.worker.active
            self.editor.edit(typing)
            result = await task
            self.assertEqual(result["status"], expected)
            if expected == "staged":
                self.assertNotEqual(initial, result["revision"])
                self.assertEqual(result["output"], "ONE\ntwo\nTHREE\n")
                self.assertEqual(
                    [e["text"] for e in self.editor.events], [result["output"]]
                )
            else:
                self.assertIsNone(self.session.staged)
                self.assertEqual(self.editor.events, [])
            self.assertEqual(self.editor.buffers["src"]["text"], typing)

    async def test_invalid_aliases(self):
        (self.root / "alias").symlink_to(self.root)
        os.link(self.root / "fixture", self.root / "link")
        for name in ("../fixture", "alias/src", "link", "./src", "/etc/passwd", "x//y"):
            with self.subTest(name=name), self.assertRaises((OSError, ValueError)):
                read_disk(self.root, name)

    def test_crlf(self):
        self.assertEqual(
            reconcile(b"a\r\nb\r\nc", b"A\r\nb\r\nc", "a\r\nb\r\nC"), "A\r\nb\r\nC"
        )

    def test_merge_tool_failure_is_not_a_conflict(self):
        with patch("draftsync.model.subprocess.run") as merge:
            for code in (-9, 255):
                merge.return_value.returncode = code
                with self.assertRaisesRegex(RuntimeError, "git merge-file failed"):
                    reconcile(b"base", b"typing", "proposed")
