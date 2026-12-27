# Does Go see the same files as the editor?

For remote builds with Tomli and python-qrcode, see the [SSH runs](remote.md).

From the repository root on Linux with Python 3.11+, Git and Go on PATH, run

```sh
python3 -m bench.oracle
python3 -m bench.rival
```

The first command checks both upstream tests. Saved files pass in lowercase. Go's
`-overlay` maps **all three** replacements, including the runtime files. The new
expectations compile but both tests fail because they open the lowercase files.
Writing each complete editor view to a fresh tree passes. Editing just the first
template again makes both tests fail. The command verifies the actual and
expected text in each failure. Every invocation uses `-count=1`. The Go compiler
can reuse build artifacts within a comparison.

The second command runs scripted events for both sets of edits, including an
edit followed by a return to identical text with a newer document version.
To replay a **recorded** session, supply its trace and corresponding results.

```sh
python3 -m bench.rival out/nvim-trace.json --runs out/nvim-runs.json
python3 -m bench.rival out/vscode-trace.json --runs out/vscode-runs.json
```

Only run trusted fixture traces. These commands execute the supplied Go source
locally. The replay starts at native capture, so it measures no editor latency
or network time. It copies only approved files from an already available,
unchanging checkout into an empty directory, overlays dirty contents and uses
`git merge-file` for proposals. Each completed attempt gets an independent
fresh write of all inputs. The replay compares every path and SHA-256 digest,
exit status and Go output except durations. With `--runs` it also checks those
results, the decision and staged text against the recorded worker.

## Reading the report

- `payload_bytes` counts distinct dirty file bytes sent to the copy baseline,
  allowing reuse across all attempts, including cancellation. `dirty_bytes`
  counts the same content before reuse. Both exclude the pre-existing saved
  checkout, metadata, framing, responses and oracle work.
- `native.recorded_content_bytes` sums the service's reported input bytes.
  These include any initial upload. If `events_missing_byte_counts` is nonempty,
  this is a lower bound. The two methods can differ in initial state and what
  they retain after cancellation.
- `runs` counts launches, including cancellation and candidate validation.
  `reruns` counts launches after the first. `interruptions` counts conflicts
  and incomplete inputs that require a decision. Explicit cancellations and
  rejected stale results have separate counts. These are counts of events,
  not judgments about how disruptive they felt.

A trace is a JSON array. Each item contains `buffers` mapping relative paths
to complete text at dispatch. Optional `versions` identifies each document
lifetime and version. Changes in `during` and `during_versions` are applied
after Go starts. A `proposal` contains `path`, `base` and replacement `text`.
Use `omit` for an array of unshared paths or `cancel: true` to stop a launch.
One item represents one attempt, including any explicit retry.

## Go source

The [Go Authors' license](upstream/LICENSE) covers the pinned source from
`golang/go` revision `9affd0ffedd88def8409d99a04ac54a53fec1dc1`.

- [multi_test.go lines 186–206](https://github.com/golang/go/blob/9affd0ffedd88def8409d99a04ac54a53fec1dc1/src/text/template/multi_test.go#L186-L206)
  supplies the expectation table and both test bodies verbatim. Each unsaved
  Go edit changes only the expected output. The two
  [runtime templates](https://github.com/golang/go/tree/9affd0ffedd88def8409d99a04ac54a53fec1dc1/src/text/template/testdata)
  start byte-for-byte as upstream.
- [exec_test.go](https://github.com/golang/go/blob/9affd0ffedd88def8409d99a04ac54a53fec1dc1/src/text/template/exec_test.go)
  supplies lines 22–23, 109–112, 270–281 and 785–913, including the original
  `testExecute` and its function map. A standalone module, trimmed imports
  and bindings for `New`, `Template` and `FuncMap` let these tests run against
  the installed Go standard library without its private test dependencies.

## Native runs

Use a clean checkout and install Draftsync as in the [README](../README.md#try-the-race). Run the native self-tests first. Put Neovim 0.11+ and Go on PATH. Set `CODE` to the desktop executable as in the [VS Code test](../editors/vscode/README.md#test-on-linux). Use a disposable machine with Xvfb for VS Code. Its test launcher disables the browser sandbox for this isolated fixture.

```sh
export GOROOT="$(go env GOROOT)"
python3 -m bench.live out
python3 -m bench.live out --copy
python3 -m bench.rival out/nvim-trace.json --runs out/nvim-runs.json
python3 -m bench.rival out/vscode-trace.json --runs out/vscode-runs.json
```

Each editor should report `cancelled`, `passed`, `superseded`, `failed`, `staged`, `conflict`. Each replay should report six matched events and no missing byte counts. Use `--editor nvim` or `--editor vscode` on the live command to run one editor. The output directory contains the exact test inputs and results. Use only these disposable files.

## Recorded comparison

These traces and byte counts are from v0.1.0. For the compressed worker protocol and current measurements, see the [remote comparison](remote.md).

[VS Code](recorded/vscode-trace.json) and [Neovim](recorded/nvim-trace.json) edited the same paths in one disposable tree in succession. Both runs included a hidden document. VS Code changed the outputs to X and Y. Neovim used NV-X and NV-Y. During an active run the first output changed to X2. The next check failed. The agent adjusted the assertion against its earlier snapshot while another edit added a comment to that same source file. The merged candidate passed. Neovim accepted the reviewed buffer, VS Code left it staged. Competing edits to the same assertion gave a conflict. Saved files were unchanged.

The recorded environment used Go 1.27.5, VS Code 1.151.1, Neovim 0.13.0 and Linux x86-64. The test driver and worker ran on Linux. For these recordings a pair of OpenSSH Unix socket forwards carried the agent requests through a second machine running macOS and back. The command above uses a direct local socket. Before either live run, the host must reject an unshared required template even though its saved file is present. A separate scripted case covers identical text with a new version.

The [VS Code copy run](recorded/vscode-copy.json) and [Neovim copy run](recorded/nvim-copy.json) use the same native capture clients. With `--copy`, a separate Python runner takes the edits from the trace, makes them in the editor and reads the resulting buffers and versions. It copies the dirty files over an isolated checkout and calls Git for merges, bypassing the Draftsync worker and proposal handler. It checks that Go is still running after the mid-run edit, reads the editor again after Go exits and compares each decision to the recorded service result. The comparison ends at staged text, before UI review or application. Both methods matched on all 12 decisions. The simpler replay above needs no editor.

| File content bytes | VS Code | Neovim |
| --- | ---: | ---: |
| Empty worker | 6,806 | 6,821 |
| Pre-seeded copy | 2,003 | 2,018 |
| Clean files sent once | 4,803 | 4,803 |

The 4,803 bytes were the module, Go test helper and license. With those removed, the input payloads tie. These are file bytes, including the canceled transfer, before JSON and base64. They exclude SSH, responses and editor traffic. The service records its serialized job size separately in `request_bytes`. No wall time or network throughput was compared.

Per editor both methods launched five jobs, including a cancellation, completed four, rejected one stale pass and returned one conflict for manual review. The sixth attempt was the conflict, stopped before execution. The review action for a clean proposal is separate from these interruptions. [VS Code results](recorded/vscode-runs.json) and [Neovim results](recorded/nvim-runs.json) can be replayed by replacing `out/` with `bench/recorded/` in the two rival commands. The observations are specific to this small trace. Wallaby is a documentation comparison only.
