"""Execute the pinned tests in fresh trees and verify what actually ran."""

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from .workload import COMMAND, PATHS, prepare


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_tree(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }


def manifest(files):
    return {p: digest(data) for p, data in files.items()}


def run(root, home, *, overlay=None, started=None, cancel=False):
    """Run Go offline. Share compiler artifacts within a comparison, never results."""
    go = shutil.which("go")
    if not go:
        raise RuntimeError("put the Go distribution's bin directory on PATH")
    env = {
        "PATH": f"{Path(go).resolve().parent}:{os.defpath}",
        "HOME": str(home),
        "TMPDIR": str(home),
        "CGO_ENABLED": "0",
        "GOPROXY": "off",
        "GOTOOLCHAIN": "local",
        "GOWORK": "off",
        "GOENV": "off",
        "GOMAXPROCS": "2",
        "LANG": "C.UTF-8",
    }
    if "GOROOT" in os.environ:
        env["GOROOT"] = os.environ["GOROOT"]
    cmd = list(COMMAND)
    if overlay:
        cmd.insert(2, f"-overlay={overlay}")
    with subprocess.Popen(
        cmd,
        cwd=root,
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ) as proc:
        try:
            if started:
                started(proc)
            if cancel:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                return None
            output = proc.communicate(timeout=180)[0].decode()
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
    tests = re.findall(r"^--- (PASS|FAIL): (\w+) ", output, re.MULTILINE)
    if (
        proc.returncode not in (0, 1)
        or [name for _, name in tests]
        != ["TestParseFilesWithData", "TestParseGlobWithData"]
        or bool(proc.returncode) != any(s == "FAIL" for s, _ in tests)
        or "(cached)" in output
    ):
        raise RuntimeError(f"Go did not execute the workload correctly:\n{output}")
    return {"exit": proc.returncode, "output": output}


def materialize(root, files):
    if files.keys() != set(PATHS):
        raise ValueError("expected exactly the declared inputs")
    root.mkdir()
    for path, data in files.items():
        target = root / path
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(data)
    if read_tree(root) != files:
        raise AssertionError("full materialization changed bytes")


def full(saved, buffers, home):
    """The oracle writes every byte, without copy, overlay or worker caches."""
    files = saved.copy()
    for name, text in buffers.items():
        files[name] = text.encode()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "oracle"
        materialize(root, files)
        return {"manifest": manifest(read_tree(root)), **run(root, home)}


def controls():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = base / "saved"
        data = prepare(root)
        saved = read_tree(root)
        home = base / "home"
        home.mkdir()
        results = {"saved": {"manifest": manifest(saved), **run(root, home)}}
        for editor in ("vscode", "nvim"):
            changes = data[editor]
            replace = {}
            for p, text in changes.items():
                target = base / editor / p
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(text.encode())
                replace[str(root / p)] = str(target)
            overlay = base / "overlay.json"
            overlay.write_text(json.dumps({"Replace": replace}))
            results[editor + "_overlay"] = run(root, home, overlay=overlay)
            results[editor] = full(saved, changes, home)
        results["mid"] = full(saved, data["vscode"] | data["mid"], home)
        if read_tree(root) != saved:
            raise AssertionError("saved tree changed")
        for name, result in results.items():
            failure = name.endswith("_overlay") or name == "mid"
            if result["exit"] != int(failure):
                raise AssertionError((name, result))
            if failure:
                actual = (
                    r"template1\n\nY\ntemplate2\n\nX2\n"
                    if name == "mid"
                    else r"template1\n\ny\ntemplate2\n\nx\n"
                )
                expected = (
                    r"template1\n\nNV-Y\ntemplate2\n\nNV-X\n"
                    if name.startswith("nvim")
                    else r"template1\n\nY\ntemplate2\n\nX\n"
                )
                for phrase in (f'"{expected}"', f'"{actual}"'):
                    if result["output"].count(phrase) != 2:
                        raise AssertionError((name, result))
        return results


if __name__ == "__main__":
    print(json.dumps(controls(), indent=2))
