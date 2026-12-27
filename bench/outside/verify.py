"""Run the fixture contract independently of Draftsync or a live editor."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from bench.outside import cases


def run(case, stage, tree, passes):
    size = sum(len(text.encode()) for text in tree.values())
    assert size < 85 * 1024, size
    with TemporaryDirectory() as temp:
        for path, text in tree.items():
            assert "\r" not in text and "\0" not in text
            target = Path(temp, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode())
        result = subprocess.run(case["command"], cwd=temp, capture_output=True, timeout=15)
    log = result.stderr.decode()
    if passes:
        assert result.returncode == 0 and log.endswith("OK\n"), log
    else:
        assert result.returncode == 1 and "FAILED (" in log, log
    detail = "OK" if passes else next(
        line for line in log.splitlines() if line.startswith(("ERROR:", "FAIL:"))
    )
    print(f"  {stage}: {size} bytes, exit {result.returncode}, {detail}", flush=True)


def merge(ours, base, theirs):
    with TemporaryDirectory() as temp:
        for name, text in zip(("ours", "base", "theirs"), (ours, base, theirs)):
            Path(temp, name).write_bytes(text.encode())
        return subprocess.run(
            ["git", "merge-file", "-p", "ours", "base", "theirs"],
            cwd=temp, capture_output=True, text=True, timeout=10,
        )


def verify(editor, case):
    print(editor, case["name"], flush=True)
    saved, initial = case["saved"], case["initial"]
    during, changes = case["during"], case["changes"]
    assert len(initial) >= 3 and initial.keys() <= saved.keys()
    assert all(saved[path] != text for path, text in initial.items())
    assert len(during) == 1 and during.keys() <= initial.keys()
    assert len(changes) >= 2 and changes.keys() <= initial.keys()
    assert during.keys().isdisjoint(changes)
    assert case["typing"].keys() == changes.keys()
    assert case["conflict"] and case["conflict"].keys() <= changes.keys()
    dirty = saved | initial
    broken = dirty | during
    run(case, "saved", saved, True)
    run(case, "initial", dirty, True)
    run(case, "during", broken, False)
    run(case, "fixed", broken | changes, True)
    merged = {}
    for path, proposed in changes.items():
        run(case, f"missing {path}", (broken | changes) | {path: initial[path]}, False)
        typed = case["typing"][path]
        assert typed.startswith(initial[path])
        result = merge(typed, initial[path], proposed)
        assert result.returncode == 0, result
        assert result.stdout == proposed + typed[len(initial[path]):]
        merged[path] = result.stdout
    run(case, "merged", broken | merged, True)
    for path, competing in case["conflict"].items():
        result = merge(competing, initial[path], changes[path])
        assert result.returncode == 1 and "<<<<<<<" in result.stdout, result
        print(f"  conflict in {path} confirmed", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to check assertions")
    print(sys.version, flush=True)
    left, right = cases("nvim"), cases("vscode")
    assert len(left) == len(right) == 2 and left[0]["name"] != left[1]["name"]
    for a, b in zip(left, right, strict=True):
        assert a["name"] == b["name"] and a["saved"] == b["saved"]
        assert a["initial"].keys() == b["initial"].keys()
        assert all(a["initial"][path] != b["initial"][path] for path in a["initial"])
        verify("nvim", a)
        verify("vscode", b)
    print("OK")
