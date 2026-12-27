"""Drive the two native hosts through the agent socket, with a fresh Go oracle."""

import argparse
import concurrent.futures
import contextlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from draftsync.__main__ import call

from . import rival
from .oracle import full, read_tree
from .workload import FIRST, SECOND, TEST, prepare


def check_omission(root, fixture):
    """The saved fixture exists. Refuse before starting a capture or command."""
    config = root.parent / "omitted.json"
    config.write_text(
        json.dumps(
            {
                "share": [p for p in fixture["paths"] if p != SECOND],
                "required": fixture["paths"],
                "command": fixture["command"],
            }
        )
    )
    result = subprocess.run(
        ["draftsync", "host", config],
        check=False,
        cwd=root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert (root / SECOND).is_file() and result.returncode == 2 and not result.stdout
    assert f"incomplete input (not shared): {SECOND}" in result.stderr, result
    print(result.stderr.strip(), flush=True)


def wait_for(predicate, proc, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"editor exited with {proc.returncode}")
        if result := predicate():
            return result
        time.sleep(0.02)
    raise TimeoutError(f"editor did not signal {predicate}")


class Live:
    def __init__(self, editor, root, folder, fixture, output):
        self.editor, self.root, self.fixture = editor, root, fixture
        self.saved = read_tree(root)
        self.output = output
        self.control = folder / "control"
        self.control.mkdir()
        self.home = folder / "home"
        self.home.mkdir()
        self.trace = []
        self.records = []
        config = folder / "config.json"
        config.write_text(
            json.dumps(
                {
                    "share": fixture["paths"],
                    "required": fixture["paths"],
                    "command": fixture["command"],
                    **(
                        fixture["options"]
                        if "options" in fixture
                        else {"go_root": os.environ["GOROOT"]}
                    ),
                }
            )
        )
        initial = folder / "initial.json"
        initial.write_text(json.dumps(fixture[editor]))
        launch = (
            ["bash", "editors/vscode/test/run.sh"]
            if editor == "vscode"
            else [
                "nvim",
                "--headless",
                "-u",
                "NONE",
                "-i",
                "NONE",
                "-n",
                "-l",
                "editors/nvim/tests/session.lua",
            ]
        )
        self.proc = subprocess.Popen([*launch, root, config, initial, self.control])

    def take(self, name):
        path = self.control / name
        wait_for(path.exists, self.proc)
        result = json.loads(path.read_bytes())
        path.unlink()
        return result

    def edit(self, changes):
        tmp = self.control / "next"
        tmp.write_text(json.dumps(changes))
        tmp.rename(self.control / "edit.json")
        self.buffers = self.take("edited.json")
        assert changes.items() <= self.buffers.items()

    def invoke(self, op, **params):
        result = call(self.socket, dict(op=op, **params))
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    def check(self, result, buffers, status):
        expect = full(self.saved, buffers, self.home)
        assert result["status"] == status, result
        assert result["manifest"] == expect["manifest"], "materialized bytes disagree"
        assert result["exit"] == expect["exit"], result
        for test in ("TestParseFilesWithData", "TestParseGlobWithData"):
            verdict = "FAIL" if expect["exit"] else "PASS"
            assert f"--- {verdict}: {test}" in result["output"], result
        self.record(result)

    def record(self, result):
        print(
            self.editor, result.get("status"), result.get("content_bytes"), flush=True
        )
        self.records.append(result)
        for suffix, items in [("trace", self.trace), ("runs", self.records)]:
            (self.output / f"{self.editor}-{suffix}.json").write_text(
                json.dumps(items, indent=2) + "\n"
            )

    def step(self, **fields):
        snap = self.invoke("snapshot")
        assert set(snap["versions"]) >= self.buffers.keys()
        self.trace.append(
            dict(buffers=self.buffers, versions=snap["versions"], **fields)
        )
        return snap["revision"]

    def exercise(self):
        self.socket = self.take("ready.json")["socket"]
        (self.control / "snapshot").touch()
        self.buffers = self.take("buffers.json")
        assert self.buffers == self.fixture[self.editor]
        original = self.buffers
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            self.step(cancel=True)
            job = pool.submit(self.invoke, "run")
            wait_for(lambda: self.invoke("status")["active"], self.proc)
            transfer = self.invoke("status")["transfer"]
            assert self.invoke("cancel")["status"] == "cancelling"
            cancelled = job.result(timeout=10)
            assert cancelled["status"] == "cancelled"
            self.record(dict(cancelled, **transfer))
            base = self.step()
            result = self.invoke("run", revision=base)
            assert result["revision"] == base
            self.check(result, original, "passed")
            revision = self.step()
            job = pool.submit(self.invoke, "run", revision=revision)
            wait_for(lambda: self.invoke("status")["active"] == revision, self.proc)
            self.edit(self.fixture["mid"])
            assert self.invoke("status")["active"] == revision
            self.trace[-1]["during"] = {FIRST: self.buffers[FIRST]}
            old = job.result(timeout=180)
            assert old["observed"] != old["revision"] == revision
            self.check(old, original, "superseded")
        assert self.invoke("run", revision=base)["status"] == "changed"
        self.step()
        self.check(self.invoke("run"), self.buffers, "failed")
        # Separate lines in the same file. Both edits must survive the merge.
        typing = "// developer is still typing\n" + original[TEST]
        self.edit({TEST: typing})
        proposed = self.fixture["vscode"][TEST].replace(r"X\n", r"X2\n")
        if self.editor == "nvim":
            proposed = proposed.replace(r"\nY\n", r"\nNV-Y\n")
        patch = {"path": TEST, "base": original[TEST], "text": proposed}
        self.step(proposal=patch)
        stage = self.invoke("propose", revision=base, path=TEST, text=proposed)
        merged = {**self.buffers, TEST: "// developer is still typing\n" + proposed}
        self.check(stage, merged, "staged")
        assert self.take("proposal.json")["text"] == merged[TEST]
        if self.editor == "nvim":
            (self.control / "apply").touch()
            self.buffers = self.take("applied.json")
            assert self.buffers == merged
        else:
            (self.control / "snapshot").touch()
            assert self.take("buffers.json") == self.buffers
        # A competing change to the same assertion must not be offered.
        self.edit({TEST: typing.replace(r"X\n", r"X3\n")})
        self.step(proposal=patch)
        conflict = self.invoke("propose", revision=base, path=TEST, text=proposed)
        assert conflict["status"] == "conflict", conflict
        self.record(conflict)
        (self.control / "snapshot").touch()
        assert self.take("buffers.json") == self.buffers
        assert read_tree(self.root) == self.saved

    def copy_comparison(self):
        """Drive the copy runner from the same native clients without using the worker."""
        self.socket = self.take("ready.json")["socket"]
        recorded = Path(__file__).with_name("recorded")
        trace = json.loads((recorded / f"{self.editor}-trace.json").read_text())
        runs = json.loads((recorded / f"{self.editor}-runs.json").read_text())
        cache, rows = {}, []

        def observe():
            snap = self.invoke("snapshot")
            texts = {
                path: self.invoke("read", revision=snap["revision"], path=path)["text"]
                for path in snap["versions"]
            }
            return texts, snap["versions"]

        for event in trace:
            before, _ = observe()
            changes = {p: t for p, t in event["buffers"].items() if before.get(p) != t}
            if changes:
                self.edit(changes)
            buffers, versions = observe()
            assert buffers == event["buffers"]
            row = rival.attempt(
                self.root,
                dict(event, buffers=buffers, versions=versions),
                cache,
                self.home,
                edit=self.edit,
                observe=observe,
            )
            rows.append(row)
            print(self.editor, "copy", row["status"], flush=True)
        report = rival.summarize(rows)
        report["native"] = rival.compare(report, runs)
        assert read_tree(self.root) == self.saved
        (self.output / f"{self.editor}-copy.json").write_text(
            json.dumps(report, indent=2) + "\n"
        )

    def close(self):
        (self.control / "stop").touch()
        try:
            if self.proc.wait(timeout=20):
                raise RuntimeError("editor failed")
        finally:
            if self.proc.poll() is None:
                self.proc.terminate()
                self.proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--editor", choices=["vscode", "nvim"])
    parser.add_argument("--copy", action="store_true", help="run the live copy control")
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        root = folder / "saved"
        fixture = prepare(root)
        check_omission(root, fixture)
        for editor in [args.editor] if args.editor else ["nvim", "vscode"]:
            (folder / editor).mkdir()
            with contextlib.closing(
                Live(editor, root, folder / editor, fixture, args.output)
            ) as live:
                if args.copy:
                    live.copy_comparison()
                else:
                    live.exercise()


if __name__ == "__main__":
    main()
