# Draftsync

Change a Go test and two templates without saving. The test on disk still passes. Give the compiler all three edits and the test fails. The running program still opens both old templates.

Draftsync lets a remote agent test the unsaved files in VS Code or Neovim. Keep typing while it runs. If you change a fixture halfway through, even a successful exit can come back `superseded`.

<p>
  <picture>
    <source media="(max-width: 767px)" srcset="docs/hero-small.svg">
    <img src="docs/hero.svg" alt="In VS Code the template changes from X to X2 while Go is running. The earlier exit 0 is superseded. The rerun on X2 fails.">
  </picture>
</p>

[Recorded run](bench/recorded/vscode-runs.json) · [Connect an editor](docs/session.md) · [Replay both editors](bench/README.md)

## The first thing to try is a copy

If you already have a native extension and an isolated checkout, copy the approved dirty buffers into it, run the command, then three-way merge the fix. Check the versions again when the result comes back.

The [copy comparison](bench/README.md#recorded-comparison) made the same decisions on both editor traces and sent **4,803 fewer bytes** per session. It already had the clean files. Draftsync uses the same copy-and-merge approach and supplies the editor integrations, the revision checks and a worker that can start empty.

Use it when your agent lives on another machine and you want to share a handful of files for a specific command. For continuous JavaScript test feedback, [Wallaby](https://wallabyjs.com/docs/features/mcp/) also gives agents coverage, execution paths and runtime values. Draftsync runs the command you choose and returns its output.

## What exactly passed?

[Go's own test](bench/upstream/multi_test.go) reads two templates. Each calls a definition in the other. In the recorded run, both outputs and the expectation change. One output changes again while Go is running.

| What Go sees | Result |
| --- | --- |
| Saved test and templates | Pass, old text |
| Compiler overlay | Fail, old runtime files |
| Three unsaved edits | Pass, new text |
| Another edit during the run | Earlier pass superseded |
| Rerun on the newer text | Fail |
| Merged fix and new typing | Pass, ready to review |

The [host](draftsync/host.py) asks for every open document on an explicit list, including hidden buffers. It [checks the set twice](draftsync/model.py). Reopening a file or undoing an edit can give identical bytes a different revision. An unshared required fixture stops the run.

The [worker](draftsync/worker.py) materializes the approved bytes in a fresh read-only tree for the compiler and the running program. It checks each file against the manifest. The host observes the editor again before reporting a result. Every verdict belongs to a revision, even if you read it much later.

A fix to one open file goes through `git merge-file` against the latest text. Draftsync tests the merged candidate before offering it. Overlap goes back for review. [Neovim](editors/nvim) checks the open buffers once more when you accept and leaves the edit unsaved. [VS Code](editors/vscode) shows a read-only diff because it cannot enforce that whole-set check during application.

[Measurements and controls](bench/README.md) include an independent full copy for every completed run. These are two traces of one workload. There is no speed claim.

## Try the race

Use Linux x86-64 or arm64 with Landlock ABI 4+, Python 3.11+, `venv` and Git. From a clean checkout, run the [scripted editor](examples/race.py) against the installed host and a real Python check.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python examples/race.py
```

```text
43  superseded  (test exited 0)
44  failed      (expected 43)
44  staged      (rerun passed)
42  on disk
```

[Use the same example in your editor](docs/session.md) or [run a remote agent over SSH](docs/session.md#put-the-agent-or-the-build-on-another-machine). Give socket access only to trusted agents. They can read shared files and execute proposed code through the configured check before you review it.

The worker needs an offline command. Sessions support up to 16 MiB of named files, UTF-8 text buffers and single-file proposals. Disk checks are optimistic. For untrusted code, use a separately isolated worker. [Full limits](docs/session.md#configure-your-own-project) · [Tests and contributor guide](AGENTS.md)

## License

[MIT](LICENSE). The Go fixtures and excerpts in the recorded runs retain the [Go Authors' license](bench/upstream/LICENSE).
