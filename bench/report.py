"""Reduce native trial logs to shareable results without paths to machines or output."""

import argparse
import hashlib
import json
from pathlib import Path

from .outside import cases


def load(path):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    result = {row["phase"]: row for row in rows}
    assert len(result) == len(rows)
    return result


def fingerprint(tree):
    data = {p: hashlib.sha256(text.encode()).hexdigest() for p, text in tree.items()}
    return digest(data)


def digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def trace(case, trials, controls):
    initial = case["saved"] | case["initial"]
    broken = initial | case["during"]
    fixed = broken | case["changes"]
    typing = {
        p: t + case["typing"][p][len(initial[p]) :] for p, t in case["changes"].items()
    }
    extra = {"check.py": initial["check.py"] + "\n# wait\n"}
    phases = {
        "cold": initial,
        "unchanged": initial,
        "input": broken,
        "patch": fixed,
        "raced": initial | extra,
        "rerun": broken | extra,
        "reconnected": initial,
        "candidate-raced": fixed | extra,
        "merged": broken | typing,
    }
    assert trials["raced"]["observed"] == trials["rerun"]["revision"]
    assert trials["candidate-raced"]["observed"] == trials["merged"]["against"]
    assert trials["reconnected"]["content_bytes"] == sum(
        len(t.encode()) for t in initial.values()
    )
    assert trials["reconnected"]["disconnected"]["response_bytes"] > 0
    for name in ("draftsync", "save", "rsync", "local"):
        native = name == "draftsync"
        for phase, tree in phases.items():
            if not native and phase in {"rerun", "reconnected", "candidate-raced"}:
                continue
            if not native and phase == "raced":
                tree = fixed
            row = trials[phase] if native else controls[name + "-" + phase]
            assert digest(row["manifest"]) == fingerprint(tree)
            assert row["exit"] == int(phase in {"input", "rerun"})
            if phase in {"raced", "candidate-raced"}:
                assert row["status"] == "superseded"
            elif native and phase in {"patch", "merged"}:
                assert row["status"] == "staged"
            else:
                assert row["status"] == ("failed" if row["exit"] else "passed")
            keep = (
                "status",
                "exit",
                "request_bytes",
                "content_bytes",
                "revision",
                "observed",
                "against",
                "disconnected",
            )
            sample = {k: row[k] for k in keep if k in row}
            if phase in {"cold", "unchanged", "input", "patch"}:
                sample["ms"] = row["ms"]
            yield dict(method=name, phase=phase, tree=fingerprint(tree), **sample)
        conflict = trials["conflict"] if native else controls[name + "-conflict"]
        assert conflict["status"] == "conflict" and set(conflict["paths"]) == set(
            case["conflict"]
        )
        yield dict(
            method=name, phase="conflict", status="conflict", paths=conflict["paths"]
        )


def main():
    if not __debug__:
        raise SystemExit("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trials", type=Path)
    parser.add_argument("controls", type=Path)
    args = parser.parse_args()
    for editor in ("nvim", "vscode"):
        for case in cases(editor):
            label = editor + "-" + case["name"]
            rows = trace(
                case,
                load(args.trials / (label + ".jsonl")),
                load(args.controls / (label + "-controls.jsonl")),
            )
            for row in rows:
                print(json.dumps(dict(trace=label, **row), sort_keys=True))


if __name__ == "__main__":
    main()
