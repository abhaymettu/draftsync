# Does Go see the same files as the editor?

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
