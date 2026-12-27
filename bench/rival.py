"""Replay trusted editor events through approved dirty copies and git merge-file."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .oracle import digest, full, manifest, read_tree, run
from .workload import FIRST, PATHS, SECOND, TEST, prepare


def merge(current, proposal):
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in (
            ("current", current),
            ("base", proposal["base"]),
            ("proposed", proposal["text"]),
        ):
            (Path(tmp) / name).write_bytes(text.encode())
        result = subprocess.run(
            ["git", "merge-file", "-p", "current", "base", "proposed"],
            check=False,
            cwd=tmp,
            capture_output=True,
            env={"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"},
        )
        if 1 <= result.returncode <= 127:
            return None
        result.check_returncode()
        return result.stdout.decode()


def normalized(output):
    # Go reports elapsed times for each test and for the package.
    return re.sub(r"(?m)(?: \([0-9.]+s\)|\t[0-9.]+s)$", "", output)


def attempt(root, event, cache, home, *, edit=None, observe=None):
    buffers = event["buffers"]
    during = event.get("during", {})
    proposal = event.get("proposal")
    versions = event.get("versions", {})
    updates = event.get("during_versions", {})
    omitted = set(event.get("omit", []))
    requested = (
        buffers.keys() | during.keys() | versions.keys() | updates.keys() | omitted
    )
    if requested.difference(PATHS):
        raise ValueError("unexpected trace path")
    if omitted:
        return {"status": "incomplete", "missing": sorted(omitted)}

    # The saved checkout is immutable across a trace. Copy declared files only.
    saved = {}
    for name in PATHS:
        source = root / name
        if source.parent.is_symlink() or source.is_symlink() or not source.is_file():
            return {"status": "incomplete", "missing": [name]}
        saved[name] = source.read_bytes()
    candidate = buffers.copy()
    if proposal:
        path = proposal["path"]
        merged = merge(buffers[path], proposal)
        if merged is None:
            return {"status": "conflict"}
        if merged == buffers[path]:
            return {"status": "unchanged"}
        candidate[path] = merged

    observed = buffers.copy()
    ticks = versions.copy()

    def advance(proc):
        if edit and during:
            edit(during)
            if proc.poll() is not None:
                raise RuntimeError("Go exited before the live edit was confirmed")
        else:
            observed.update(during)
            ticks.update(updates)

    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp)
        for name in PATHS:
            target = tree / name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(root / name, target)

        # A warm shared base and session-wide reuse of every received dirty blob.
        # Also count the logical cost before deduplication.
        sent = logical = 0
        for name, text in candidate.items():
            blob = text.encode()
            if saved[name] == blob:
                continue
            logical += len(blob)
            key = digest(blob)
            if key not in cache:
                cache[key] = blob
                sent += len(blob)
            (tree / name).write_bytes(cache[key])
        actual = manifest(read_tree(tree))
        result = run(tree, home, started=advance, cancel=event.get("cancel", False))
        row = {"payload_bytes": sent, "dirty_bytes": logical, "manifest": actual}
        if result is None:
            return dict(row, status="cancelled")

    if observe:
        observed, ticks = observe()
    stale = observed != buffers or ticks != versions
    oracle = full(saved, candidate, home)
    if (
        actual != oracle["manifest"]
        or result["exit"] != oracle["exit"]
        or normalized(result["output"]) != normalized(oracle["output"])
    ):
        raise AssertionError((row, result, oracle))
    if stale:
        status = "superseded"
    elif result["exit"]:
        status = "failed"
    elif proposal:
        status = "staged"
        row["text"] = merged
    else:
        status = "passed"
    return dict(row, status=status, oracle_match=True, **result)


def replay(root: Path, trace: list) -> dict:
    """One event per attempted execution, including explicit reruns."""
    cache = {}
    with tempfile.TemporaryDirectory() as home:
        rows = [attempt(root, event, cache, Path(home)) for event in trace]
    return summarize(rows)


def summarize(rows):
    runs = sum("manifest" in r for r in rows)
    return {
        "attempts": len(rows),
        "runs": runs,
        "reruns": max(0, runs - 1),
        "completed": sum("exit" in r for r in rows),
        "stale_rejections": sum(r["status"] == "superseded" for r in rows),
        "interruptions": sum(r["status"] in ("conflict", "incomplete") for r in rows),
        "cancellations": sum(r["status"] == "cancelled" for r in rows),
        "payload_bytes": sum(r.get("payload_bytes", 0) for r in rows),
        "dirty_bytes": sum(r.get("dirty_bytes", 0) for r in rows),
        "events": rows,
    }


def compare(report, records):
    """Require parity with the captured service results, excluding elapsed time."""
    missing = []
    for i, (row, record) in enumerate(zip(report["events"], records, strict=True)):
        for field in ("status", "exit", "text"):
            if row.get(field) != record.get(field):
                raise AssertionError(f"event {i}: {field} mismatch")
        if "exit" in row:
            if row["manifest"] != record["manifest"]:
                raise AssertionError(f"event {i}: materialized bytes differ")
            if normalized(row["output"]) != normalized(record["output"]):
                raise AssertionError(f"event {i}: Go diagnostics differ")
        if "manifest" in row and "content_bytes" not in record:
            missing.append(i)
    return {
        "matched_events": len(records),
        "recorded_content_bytes": sum(r.get("content_bytes", 0) for r in records),
        "events_missing_byte_counts": missing,
    }


def example(data, editor):
    initial = data[editor]
    mid = {FIRST: initial[FIRST].replace("X{{", "X2{{")}
    edited = initial | mid
    old = initial[TEST]
    proposal = {"path": TEST, "base": old, "text": old.replace(r"X\n", r"X2\n")}
    typed = "// Continue editing.\n" + old
    overlap = old.replace(r"X\n", r"X3\n")
    return [
        {"buffers": initial, "during": mid},
        {"buffers": edited},
        {"buffers": edited | {TEST: typed}, "proposal": proposal},
        {"buffers": edited | {TEST: overlap}, "proposal": proposal},
        {"buffers": initial, "omit": [SECOND]},
        {"buffers": initial, "cancel": True},
        {"buffers": initial, "versions": {FIRST: "1"}, "during_versions": {FIRST: "3"}},
        {"buffers": initial},
    ]


def check_example(root, data, editor):
    trace = example(data, editor)
    before = read_tree(root)
    report = replay(root, trace)
    rows = report["events"]
    expected = [
        "superseded",
        "failed",
        "staged",
        "conflict",
        "incomplete",
        "cancelled",
        "superseded",
        "passed",
    ]
    if [r["status"] for r in rows] != expected or rows[0]["exit"] or rows[6]["exit"]:
        raise AssertionError(rows)
    if rows[2]["text"] != "// Continue editing.\n" + trace[2]["proposal"]["text"]:
        raise AssertionError("merge dropped an edit")
    if read_tree(root) != before or rows[-1]["payload_bytes"]:
        raise AssertionError("saved tree changed or repeated blobs resent")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "trace", nargs="?", type=Path, help="trusted local JSON event list"
    )
    parser.add_argument(
        "--runs", type=Path, help="compare each corresponding native result"
    )
    args = parser.parse_args()
    if args.runs and not args.trace:
        parser.error("--runs requires a trace")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        data = prepare(root)
        if args.trace:
            report = replay(root, json.loads(args.trace.read_text()))
            if args.runs:
                report["native"] = compare(report, json.loads(args.runs.read_text()))
        else:
            report = {
                name: check_example(root, data, name) for name in ("vscode", "nvim")
            }
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
