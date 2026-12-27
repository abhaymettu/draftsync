<a name="working-on-draftsync"></a>

# Working on Unsaved

Use Python 3.11+, Git and a Linux x86-64 or arm64 worker with Landlock ABI 4+ enabled. The service uses the standard library. Install in a separate environment from the repository root.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python examples/race.py
python -m unittest -v
```

Expect the four lines in [Try the race](README.md#try-the-race) and a suite ending in `OK`. Reinstall after changing Python files. The demo imports the installed version. For the four SSH races and matched controls, use the [remote benchmark](bench/remote.md). For Go, use the [benchmark guide](bench/README.md). For native editor tests, follow [Neovim](editors/nvim/README.md) and [VS Code](editors/vscode/README.md).

- [CLI](draftsync/__main__.py) sends one JSON request per Unix connection. Only the editor channel in [host.py](draftsync/host.py) can request acceptance. Keep stdout machine-readable.
- [model.py](draftsync/model.py) owns canonical paths, stable capture and merge. Only explicit paths count. Preserve lifetime changes even when text is identical. An absent required file is an error before execution.
- [transport.py](draftsync/transport.py) associates every response with a revision. Drain cancellation through its acknowledgement or drop the connection. Never attribute a late pass to a newer observation.
- [wire.py](draftsync/wire.py) encodes a splice per changed path. Protocol 2 requires the same version at both ends. Erase the base on disconnect. Retry once only with explicit opt-in and a fresh capture. Recheck pins and redo merges.
- [worker.py](draftsync/worker.py) materializes a new tree per attempt. [restrict.py](draftsync/restrict.py) runs in a fresh child before the workload. Fail closed if restrictions are unavailable. Do not fall back to an existing checkout.
- [Native clients](editors) must leave disk untouched. Retain the final synchronous guard for Neovim. Stage a diff where compare-and-apply is unavailable. Every change list stays read-only, including lists reduced to one change.

Use disposable fixtures. Executing the tests runs local code, and the editor drivers change open buffers. Stop the session to discard its in-memory state. Keep real session traces, local configs and socket paths out of commits. Keep the historical Go traces in [recorded](bench/recorded). Only publish sanitized synthetic measurements from the pinned [outside fixtures](bench/outside). Check the manifests and diagnostics before replacing these files. Building and testing require no publishing credentials.
