"""A scripted editor driving the installed host and worker over their real transports."""

import concurrent.futures
import json
from pathlib import Path
import subprocess
import threading
import time

from draftsync.__main__ import call

EXAMPLES = Path(__file__).resolve().parent


def main():
    root = EXAMPLES / "receipt"
    check = (root / "check.py").read_text()
    buffers = {
        "check.py": {
            "text": "import time\ntime.sleep(0.4)\n" + check.replace("42", "43"),
            "version": "a:1",
        },
        "receipt.txt": {"text": "total 43\n", "version": "b:1"},
    }
    with subprocess.Popen(
        ["draftsync", "host", EXAMPLES / "receipt.json"],
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as host:
        ready = json.loads(host.stdout.readline())

        def editor():
            for raw in host.stdout:
                req = json.loads(raw)
                if req.get("op") == "capture":
                    print(
                        json.dumps(dict(id=req["id"], buffers=buffers)),
                        file=host.stdin,
                        flush=True,
                    )

        thread = threading.Thread(target=editor, daemon=True)
        thread.start()

        def ask(op, **args):
            result = call(ready["socket"], dict(op=op, **args))
            if "error" in result:
                raise RuntimeError(result["error"])
            return result

        try:
            base = ask("snapshot")["revision"]
            with concurrent.futures.ThreadPoolExecutor(1) as pool:
                job = pool.submit(ask, "run", revision=base)
                while not job.done() and not ask("status")["active"]:
                    time.sleep(0.01)
                buffers["receipt.txt"] = {"text": "total 44\n", "version": "b:2"}
                old = job.result()
            assert (
                old["revision"] == base
                and old["status"] == "superseded"
                and old["exit"] == 0
            ), old
            print("43  superseded  (test exited 0)")
            latest = ask("run")
            assert latest["status"] == "failed" and "total 44" in latest["output"], (
                latest
            )
            print("44  failed      (expected 43)")
            original = buffers["check.py"]["text"]
            buffers["check.py"] = {
                "text": original + "\n# still typing\n",
                "version": "a:2",
            }
            fix = ask(
                "propose",
                revision=base,
                path="check.py",
                text=original.replace("43", "44"),
            )
            assert fix["status"] == "staged" and fix["text"].endswith(
                "# still typing\n"
            ), fix
            print("44  staged      (rerun passed, typing preserved)")
            assert (root / "receipt.txt").read_text() == "total 42\n" and (
                root / "check.py"
            ).read_text() == check
            print("42  on disk")
        finally:
            host.stdin.close()
            host.wait(timeout=10)
            thread.join(timeout=2)


if __name__ == "__main__":
    main()
