"""One private, ephemeral content store per editor connection."""

import os
import select
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .model import digest, line
from .wire import pack, restore, size, unpack


def send(**message):
    sys.stdout.buffer.write(pack(message))
    sys.stdout.buffer.flush()


def execute(root, scratch, job):
    env = dict(
        PATH=os.defpath,
        HOME=str(scratch),
        TMPDIR=str(scratch),
        LANG="C.UTF-8",
        LC_ALL="C.UTF-8",
        CGO_ENABLED="0",
        GOPROXY="off",
        GOENV="off",
        GOWORK="off",
        GOTOOLCHAIN="local",
        GOMAXPROCS="2",
        PYTHONDONTWRITEBYTECODE="1",
    )
    if job.get("go_root"):
        go = Path(job["go_root"]).resolve(strict=True)
        if not (go / "bin/go").is_file() or go == Path("/"):
            raise ValueError("invalid Go distribution")
        env.update(GOROOT=str(go), PATH=f"{go}/bin:{os.defpath}")
    launcher = Path(__file__).with_name("restrict.py").resolve()
    proc = subprocess.Popen(
        [sys.executable, "-IS", launcher, *job["command"]],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        cwd=root,
        start_new_session=True,
    )
    output = bytearray()
    try:
        send(started=job["revision"])
        deadline = time.monotonic() + job["timeout"]
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("workload timed out")
            readable, _, _ = select.select([sys.stdin, proc.stdout], [], [], 0.2)
            if sys.stdin in readable:
                # A disconnected editor closes the pipe, including across ssh.
                raise InterruptedError("cancelled")
            if proc.stdout in readable:
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.01)
                output.extend(chunk)
                if len(output) > 1024 * 1024:
                    raise ValueError("workload exceeded 1 MiB of output")
        return dict(exit=proc.returncode, output=output.decode(errors="replace"))
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        proc.stdout.close()


def run(job, files, manifest):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "tree"
        scratch = Path(folder) / "work"
        root.mkdir()
        scratch.mkdir()
        for name, data in files.items():
            if data is not None:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        actual = {
            p: digest((root / p).read_bytes()) if key is not None else None
            for p, key in manifest.items()
        }
        if actual != manifest:
            raise ValueError("materialization mismatch")
        return dict(
            revision=job["revision"],
            tree=digest(line(actual)),
            **execute(root, scratch, job),
        )


def worker():
    files = {}
    # The client waits for started before sending a cancellation frame.
    stream = sys.stdin.buffer
    while header := stream.read(4):
        try:
            job, payload = unpack(stream.read(size(header)))
            if "cancel" in job:
                send(cancelled=job["cancel"])
                continue
            if not files:
                settings = job["settings"]
            files, manifest = restore(job, payload, files)
            send(**run(dict(settings, revision=job["revision"]), files, manifest))
        except InterruptedError:
            # Next frame is the cancellation barrier, or EOF on disconnect.
            continue
        except Exception as exc:
            send(error=str(exc))
            return


if __name__ == "__main__":
    worker()
