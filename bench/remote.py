"""Run the outside cases in native editors against a disposable SSH worker."""

import argparse
import concurrent.futures
import contextlib
import ctypes
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from draftsync.__main__ import call

from .live import Live, wait_for
from .oracle import manifest, read_tree
from .outside import cases

PRIVATE = [".env", "private/notes.txt", "outside.txt"]
# Pauses for racing the transport are separate from unpaused cost samples.
CHECK = """import pathlib,os,time,sys
for p in ('.env','private/notes.txt','outside.txt'):
    assert not pathlib.Path(p).exists(),p
print('worker',os.uname().release,flush=True)
if pathlib.Path('check.py').read_text().endswith('# wait\\n'):
    time.sleep(3)
os.execv(sys.argv[1],sys.argv[1:])"""


def write(root, tree):
    for name, text in tree.items():
        f = root / name
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes(text.encode())


def tests(output):
    return [
        s for s in output.splitlines() if s.startswith(("test_", "ERROR:", "FAIL:"))
    ]


def oracle(case, tree):
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        write(root, tree)
        result = subprocess.run(
            case["command"],
            check=False,
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
        )
        assert tests(result.stdout.decode()), result
        return (
            manifest(read_tree(root)),
            result.returncode,
            tests(result.stdout.decode()),
        )


@contextlib.contextmanager
def watch(root):
    # Arm only after the harness has deliberately opened an excluded decoy.
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    assert fd >= 0
    try:
        for name in PRIVATE:
            assert libc.inotify_add_watch(fd, os.fsencode(root / name), 1) >= 0
        yield
        try:
            event = os.read(fd, 4096)
        except BlockingIOError:
            return
        raise AssertionError(f"unexpected access to a decoy file: {event!r}")
    finally:
        os.close(fd)


def timer(fn, *args, **kwargs):
    t = time.perf_counter_ns()
    row = fn(*args, **kwargs)
    return dict(row, ms=round((time.perf_counter_ns() - t) / 1e6, 2))


def race(live, case, cut, log):
    initial = case["saved"] | case["initial"]
    broken = initial | case["during"]
    typing = case["typing"]
    changes = case["changes"]
    fixed = broken | changes
    merged = {p: t + typing[p][len(initial[p]) :] for p, t in changes.items()}
    extra = {"check.py": initial["check.py"] + "\n# wait\n"}
    request = [{"path": p, "text": t} for p, t in changes.items()]
    ask = live.invoke

    def check(row, tree, status, phase):
        hashes, code, names = oracle(case, tree)
        assert row["manifest"] == hashes
        assert row["status"] == status and row["exit"] == code, (
            status,
            row["status"],
            row["output"],
        )
        assert tests(row["output"]) == names, (tests(row["output"]), names)
        assert "sentinel" not in str(row)
        log(phase, {k: v for k, v in row.items() if k not in ("changes", "discarded")})

    def review():
        (live.control / "review").touch()
        return live.take("reviewed.json")

    base = ask("snapshot")
    assert set(base["versions"]) == set(case["initial"])
    for p in PRIVATE:
        assert (
            "not shared"
            in call(
                live.socket, {"op": "read", "revision": base["revision"], "path": p}
            )["error"]
        )
    check(timer(ask, "run", revision=base["revision"]), initial, "passed", "cold")
    check(timer(ask, "run"), initial, "passed", "unchanged")
    live.edit(case["during"])
    check(timer(ask, "run"), broken, "failed", "input")
    staged = timer(ask, "propose", revision=base["revision"], changes=request)
    check(staged, fixed, "staged", "patch")
    assert {
        c["path"]: c["text"] for c in live.take("proposal.json")["changes"]
    } == changes

    def interrupt(op, action, **params):
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            task = pool.submit(ask, op, **params)
            wait_for(lambda: task.done() or ask("status")["active"], live.proc, 60)
            if task.done():
                raise AssertionError(task.result())
            active = ask("status")["active"]
            assert active
            action(active)
            return task.result(timeout=100)

    live.edit(case["initial"] | extra)
    orig = ask("snapshot")

    def edit_while_running(active):
        live.edit(case["during"])
        assert ask("status")["active"] == active

    stale = interrupt("run", edit_while_running, revision=orig["revision"])
    assert (
        stale["exit"] == 0
        and stale["observed"] != orig["revision"] == stale["revision"]
    )
    check(stale, initial | extra, "superseded", "raced")
    assert ask("run", revision=orig["revision"])["status"] == "changed"
    check(ask("run"), broken | extra, "failed", "rerun")

    if cut:

        def lose(active):
            live.edit({**case["initial"], "check.py": initial["check.py"]})
            assert ask("status")["active"] == active
            subprocess.run([cut], check=True, timeout=15)

        replay = interrupt("run", lose)
        assert replay["disconnected"]["response_bytes"] > 0 and replay[
            "content_bytes"
        ] == sum(len(b.encode()) for b in initial.values())
        check(replay, initial, "passed", "reconnected")
        live.edit(case["during"] | extra)

    latest = ask("snapshot")

    def more_typing(active):
        live.edit({**typing, "check.py": initial["check.py"]})
        assert ask("status")["active"] == active

    stage = interrupt(
        "propose", more_typing, revision=latest["revision"], changes=request
    )
    (discarded,) = stage["discarded"]
    check(discarded, fixed | extra, "superseded", "candidate-raced")
    check(stage, broken | merged, "staged", "merged")
    assert {
        c["path"]: c["text"] for c in live.take("proposal.json")["changes"]
    } == merged
    assert set(review()["paths"]) == changes.keys()
    live.edit(case["conflict"])
    assert "error" in review()
    conflict = ask("propose", revision=latest["revision"], changes=request)
    assert (
        conflict["status"] == "conflict"
        and set(conflict["paths"]) == case["conflict"].keys()
    )
    log("conflict", conflict)
    (live.control / "snapshot").touch()
    assert live.take("buffers.json") == live.buffers
    assert not (live.control / "proposal.json").exists()


def main():
    if not __debug__:
        raise SystemExit("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--ssh", help="dedicated SSH host with the same Draftsync installed"
    )
    parser.add_argument(
        "--cut", help="absolute executable to interrupt this isolated SSH transport"
    )
    parser.add_argument("--editor", choices=("nvim", "vscode"))
    parser.add_argument("--case", choices=("tomli", "qrcode"))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    if args.cut and (not args.ssh or not os.path.isabs(args.cut)):
        parser.error("cut requires SSH and absolute path")
    if args.ssh and not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_@.:-]*", args.ssh):
        parser.error("invalid SSH alias")
    args.out.mkdir(parents=True, exist_ok=True)
    for editor in [args.editor] if args.editor else ("nvim", "vscode"):
        for case in cases(editor):
            if args.case and case["name"] != args.case:
                continue
            label = editor + "-" + case["name"] + ("-controls" if args.compare else "")
            with (
                tempfile.TemporaryDirectory() as d,
                (args.out / (label + ".jsonl")).open("w") as file,
            ):
                folder = Path(d)
                root = folder / "saved"
                write(root, case["saved"] | {p: "disk sentinel\n" for p in PRIVATE})
                fixture = {
                    "paths": sorted(case["saved"]),
                    "command": [
                        "/usr/bin/python3",
                        "-ISB",
                        "-c",
                        CHECK,
                        *case["command"],
                    ],
                    "options": {
                        "ssh": args.ssh,
                        "reconnect": True,
                        "exclude": PRIVATE[:2],
                        "timeout": 45,
                    },
                }
                fixture[editor] = case["initial"] | {".env": "open sentinel\n"}

                def log(phase, row, label=label):
                    print(
                        label,
                        phase,
                        row.get("status"),
                        row.get("request_bytes"),
                        row.get("ms"),
                        flush=True,
                    )
                    print(json.dumps(dict(row, phase=phase)), file=file, flush=True)

                with contextlib.closing(
                    Live(editor, root, folder, fixture, args.out)
                ) as live:
                    live.socket = live.take("ready.json")["socket"]
                    with watch(root):
                        if args.compare:
                            from .controls import compare

                            compare(live, case, args.ssh, log)
                        else:
                            race(live, case, args.cut, log)
                    assert read_tree(root) == live.saved
                print(label, "disk unchanged, excluded reads 0", flush=True)


if __name__ == "__main__":
    main()
