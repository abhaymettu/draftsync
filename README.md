<a name="draftsync"></a>

# Unsaved

You’re changing a parser and its test data across three unsaved tabs. Your agent runs the tests over SSH. Halfway through, you change the input from days to hours. The tests pass. Which version worked?

Unsaved (formerly Draftsync) gives the agent the files you choose from VS Code or Neovim. It ties each result to the exact revision the remote worker tested, even if you keep typing or the connection drops.

<p>
  <picture>
    <source media="(max-width: 767px)" srcset="docs/hero-small.svg">
    <img src="docs/hero.svg" alt="In VS Code the retention policy changes from days to hours during a remote Tomli run. The earlier exit 0 is superseded. The rerun on hours fails.">
  </picture>
</p>

[See the four remote runs](bench/remote.md) · [Connect an editor](docs/session.md) · [Try the race](#try-the-race)

## The fix needs two files

The lexer has to recognize `24h`. The parser has to turn it into 86,400 seconds. While the agent tests both changes, you add a comment to each file. Unsaved discards the earlier verdict, merges both changes into your newer text and runs the tests again. If either file conflicts, it holds the entire patch.

Both editors show the tested patch for review. **Multi-file review is read-only.** Neither editor can replace all the buffers in one guarded operation. For a single-file proposal, [Neovim](editors/nvim) can check the buffers again and apply an unsaved edit. [VS Code](editors/vscode) shows a diff.

## When to run it remotely

If the tests run on your laptop, a local editor runner is simpler. It was also the fastest option in these runs. For continuous JavaScript feedback, [Wallaby](https://wallabyjs.com/docs/features/mcp/) gives agents coverage, execution paths and runtime values.

When the build lives elsewhere, you can copy approved buffers into a remote checkout, compare versions when the result comes back and use Git to merge fixes. That worked too. Unsaved packages those checks with an empty worker and a small transfer for the next edit.

In the VS Code parser run, the two-file fix took **194 bytes** to send. The same patch took **1,064 bytes** with rsync and **6,905 bytes** saving compressed files over SSH. Whole-file saves won on the first upload and on the small input change. These are [application requests on one trace](bench/remote.md), excluding SSH and replies.

## What the worker actually sees

1. The [host](draftsync/host.py) asks the editor for named documents, including hidden buffers, and reads other approved files from disk. It [checks the set twice](draftsync/model.py). Reopening a document can give identical bytes a different revision. An unshared required input stops the run.
2. The [sender](draftsync/wire.py) keeps the common beginning and end of each changed file and sends the new middle. The [worker](draftsync/worker.py) checks the reconstructed hashes, writes a fresh tree and checks the bytes again. Source and runtime fixtures go together. [Go’s own template test](bench/README.md) shows why a compiler overlay alone can miss half the change.
3. The host observes the editor again before returning a verdict. If SSH drops, the result is unknown. For commands safe to repeat, [opt in to one retry](docs/session.md#put-the-agent-or-the-build-on-another-machine). The next connection starts with a full snapshot. A run pinned to an older revision stops if the editor has moved on.

## Try the race

The editor can run on a POSIX machine and connect over SSH. The worker needs Linux x86-64 or arm64 with Landlock ABI 4+. This [local demo](examples/race.py) runs both sides on Linux. Start from a clean checkout with Python 3.11+, `venv` and Git.

The CLI and Python import are still `draftsync`. In [VS Code](editors/vscode), **Unsaved: Start** runs `draftsync.start` in the `draftsync.draftsync` extension. In [Neovim](editors/nvim), use `:DraftsyncStart`.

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

The worker runs offline. Landlock limits file access and blocks TCP connections. Use system tools and include project dependencies in the fixed list of shared files (16 MiB total). A virtual environment under your home directory is outside the worker’s access. Open buffers must be UTF-8. Disk checks are optimistic. For untrusted code, use a separately isolated worker. [Full limits](docs/session.md#configure-your-own-project) · [Tests and contributor guide](AGENTS.md)

## License

[MIT](LICENSE). The Go fixtures and excerpts in the recorded runs retain the [Go Authors' license](bench/upstream/LICENSE). The [Tomli and python-qrcode fixtures](bench/outside) retain their upstream licenses.
