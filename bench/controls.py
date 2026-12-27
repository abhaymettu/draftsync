"""Matched native capture with three alternative ways to execute a test."""

import contextlib
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

from .oracle import manifest, read_tree
from .remote import oracle, tests, timer, write

# Only use the checked-in fixtures on a disposable trusted account. The save
# control retains a remote working directory, sending changed whole files only.
SERVER = r"""
import hashlib, json, pathlib, struct, subprocess, sys, tempfile, zlib

stream = sys.stdin.buffer
with tempfile.TemporaryDirectory(prefix='ds-',dir='/tmp') as folder:
    print(folder, flush=True)
    root = pathlib.Path(folder)
    while header := stream.read(4):
        data = stream.read(struct.unpack('>I',header)[0])
        files, pause = json.loads(zlib.decompress(data))
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_bytes(text.encode())
        hashes = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in root.rglob('*') if p.is_file()}
        if pause:
            print('ready',flush=True)
            assert stream.read(1)==b'!'
        run = subprocess.run(['/usr/bin/python3','-ISB','check.py'],cwd=root,
                             stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=15)
        print(json.dumps(dict(manifest=hashes,exit=run.returncode,output=run.stdout.decode())),flush=True)
"""


@contextlib.contextmanager
def runner(method, alias):
    if method == "local":

        def local(tree, interrupt):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                write(root, tree)
                hashes = manifest(read_tree(root))
                if interrupt:
                    interrupt()
                run = subprocess.run(
                    ["/usr/bin/python3", "-ISB", "check.py"],
                    cwd=root,
                    check=False,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=15,
                )
                return {
                    "manifest": hashes,
                    "exit": run.returncode,
                    "output": run.stdout.decode(),
                    "request_bytes": 0,
                }

        yield local
        return
    cmd = [
        "ssh",
        "-T",
        alias,
        shlex.join(["/usr/bin/python3", "-ISB", "-u", "-c", SERVER]),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        remote = proc.stdout.readline().decode().strip()
        assert re.fullmatch(r"/tmp/ds-[a-z0-9_]+", remote), remote
        previous = {}

        def execute(tree, interrupt):
            fresh = {p: t for p, t in tree.items() if previous.get(p) != t}
            sent = 0
            if method == "rsync" and fresh:
                with tempfile.TemporaryDirectory() as source:
                    write(Path(source), fresh)
                    stats = subprocess.check_output(
                        [
                            "rsync",
                            "-rcz",
                            "--no-implied-dirs",
                            "--stats",
                            "-e",
                            shutil.which("ssh"),
                            source + "/",
                            alias + ":" + remote + "/",
                        ],
                        env=dict(os.environ, LC_ALL="C"),
                        text=True,
                        timeout=80,
                    )
                sent = int(
                    re.search(r"Total bytes sent: ([0-9,]+)", stats)[1].replace(",", "")
                )
                fresh = {}
            body = zlib.compress(
                json.dumps([fresh, bool(interrupt)], separators=(",", ":")).encode()
            )
            proc.stdin.write(struct.pack(">I", len(body)) + body)
            proc.stdin.flush()
            if interrupt:
                assert proc.stdout.readline() == b"ready\n"
                interrupt()
                proc.stdin.write(b"!")
                proc.stdin.flush()
            row = json.loads(proc.stdout.readline())
            previous.update(tree)
            row["request_bytes"] = sent + 4 + len(body) + int(bool(interrupt))
            return row

        try:
            yield execute
        finally:
            proc.stdin.close()
            assert proc.wait(timeout=25) == 0


def merge(case, current):
    changes = {}
    conflicts = []
    with tempfile.TemporaryDirectory() as folder:
        files = [Path(folder) / p for p in ("current", "base", "proposal")]
        for p, text in case["changes"].items():
            for f, t in zip(files, (current[p], case["initial"][p], text)):
                f.write_bytes(t.encode())
            result = subprocess.run(
                ["git", "merge-file", "-p", *files], check=False, stdout=subprocess.PIPE
            )
            assert result.returncode in (0, 1)
            if result.returncode:
                conflicts.append(p)
            else:
                changes[p] = result.stdout.decode()
    return ({}, conflicts) if conflicts else (changes, [])


def compare(live, case, alias, log):
    def capture():
        snap = live.invoke("snapshot")
        revision = snap["revision"]
        tree = {
            p: live.invoke("read", revision=revision, path=p)["text"]
            for p in case["saved"]
        }
        return revision, tree

    for method in ["local", "save", "rsync"] if alias else ["local"]:
        live.edit(case["initial"])
        with runner(method, alias) as execute:

            def measure(phase, expected, patch=False, interrupt=None, method=method):
                def step():
                    revision, tree = capture()
                    if patch:
                        changes, conflicts = merge(case, tree)
                        assert not conflicts
                        tree.update(changes)
                    assert tree == expected
                    result = execute(tree, interrupt)
                    result["changed"] = revision != live.invoke("snapshot")["revision"]
                    return result

                row = timer(step)
                assert (row["manifest"], row["exit"], tests(row["output"])) == oracle(
                    case, expected
                )
                assert row["changed"] == bool(interrupt)
                row["status"] = (
                    "superseded" if interrupt else "failed" if row["exit"] else "passed"
                )
                log(method + "-" + phase, row)

            initial = case["saved"] | case["initial"]
            broken = initial | case["during"]
            fixed = broken | case["changes"]
            measure("cold", initial)
            measure("unchanged", initial)
            live.edit(case["during"])
            measure("input", broken)
            measure("patch", fixed, True)
            measure("raced", fixed, True, lambda: live.edit(case["typing"]))
            merged = {
                p: t + case["typing"][p][len(initial[p]) :]
                for p, t in case["changes"].items()
            }
            measure("merged", broken | merged, True)
            live.edit(case["conflict"])
            changes, conflicts = merge(case, capture()[1])
            assert not changes and set(conflicts) == case["conflict"].keys()
            log(method + "-conflict", {"status": "conflict", "paths": conflicts})
            (live.control / "snapshot").touch()
            assert live.take("buffers.json") == live.buffers
