# Give one agent access to one working set

Use a trusted project, a trusted agent and a worker you control. Someone who can connect to the session can **read every shared file and run the configured command on proposed source code**. A proposal can execute before you review it. Use a disposable, isolated machine for code you wouldn't run yourself.

## Start from the receipt example

Install the same checkout on both machines with `python3 -m pip install .` in a Python 3.11+ environment. Put its `draftsync` executable on the editor's PATH outside the workspace. The host needs Git for three-way merges. The worker runs on Linux x86-64 or arm64 with Landlock ABI 4 or later enabled. The editor can also run on a POSIX system with an SSH connection to such a worker.

From the checkout, get the absolute path of [examples/receipt.json](../examples/receipt.json). Open **only** [examples/receipt](../examples/receipt) as your workspace. Keep the config outside that directory. Disable auto-save for this exercise.

- [VS Code desktop](../editors/vscode/README.md) · Load the extension and run **Draftsync: Start**. Enter the config path and use **Draftsync: Copy Socket**.
- [Neovim](../editors/nvim/README.md) · Add the plugin to your runtime path, start in the receipt directory and run `:DraftsyncStart /absolute/path/to/receipt.json`. Copy the socket path from the ready message.

Change `42` to `43` in both files. Leave both edits unsaved. From a shell with the CLI on PATH, substitute the path printed by this editor.

```sh
export DRAFTSYNC_SOCKET=/tmp/draftsync-EXAMPLE/agent.sock
draftsync run
```

The JSON response should contain `"status":"passed"` and `"output":"total 43\n"`. The saved program still prints `total 42`. Change just the text file to `total 44` and rerun. The check now fails. With `jq` available, ask for a fix based on the open source buffer.

```sh
rev=$(draftsync snapshot | jq -r .revision)
draftsync read "$rev" check.py |
  jq -j .text | sed 's/total 43/total 44/' |
  draftsync propose "$rev" check.py
```

Look for `staged`. In Neovim use `:DraftsyncReview`, then `:DraftsyncApply` from that diff. Undo with `u` in the edited buffer. In VS Code use **Draftsync: Review Staged Proposal** and make any desired change yourself. Stop with `:DraftsyncStop` or **Draftsync: Stop**. Quit without saving to discard the exercise.

### Test two changes together

With both files still open, use the same receipt example to try a two-file fix. This replaces the expected value and the receipt in the candidate.

```sh
rev=$(draftsync snapshot | jq -r .revision)
draftsync read "$rev" check.py |
  jq '[{path:"check.py",text:(.text | sub("total [0-9]+";"total 45"))},
       {path:"receipt.txt",text:"total 45\n"}]' |
  draftsync patch "$rev" | jq '{status,output,files:[.changes[].path]}'
```

Expect `staged`, `total 45` and both paths. Open the review in your editor. A list of replacements is always review-only, even if only one change remains. Neither client can atomically replace multiple open documents. The editor keeps your current text and disk intact. If you edit again, request a new proposal before using the diff.

## Put the agent or the build on another machine

**Remote agent.** Keep the host next to the editor. Use a private directory on the agent machine and OpenSSH stream-local forwarding. This gives the agent access to the existing session without a network listener. Replace `builder` with your trusted SSH alias. Use a fresh directory and keep the tunnel open for the session.

```sh
remote=$(ssh builder 'mktemp -d /tmp/draftsync.XXXXXXXXXX')
test -n "$remote" || exit 1
echo "$remote/agent.sock"
ssh -NT -o ExitOnForwardFailure=yes \
  -R "$remote/agent.sock:$DRAFTSYNC_SOCKET" builder
```

On the agent machine, set `DRAFTSYNC_SOCKET` to the printed **remote** path. Run the same CLI commands. The agent only needs the CLI. End the tunnel with Ctrl-C and remove its socket and empty temporary directory. Stop the editor session to revoke access. Anyone running as the same user may have access while the session is open.

**Remote build.** Add `"ssh": "builder"` to the trusted config before starting. The host launches `ssh -T` with a fixed `draftsync worker --protocol 2` command. Check that `ssh -T builder 'draftsync --help'` works without interaction, activation scripts or extra stdout. If you omit `ssh`, the worker is local. You can use either or both arrangements. The worker never needs a checkout. Use matching host and worker releases. Version 0.2 uses binary frames incompatible with 0.1.

**After a disconnect.** The old command may still finish. By default the caller gets an error and can run again. For an offline check that is safe to repeat, set `"reconnect": true`. A dropped worker stream can trigger one new attempt. The host captures the editor again, checks any pinned revision and merges any proposal again. The first request on the new connection sends the whole approved set. The `disconnected` field describes the lost attempt. There is no exactly-once guarantee. Timeouts and validation errors stop the run.

## Configure your own project

Start with a literal list of files, including build metadata and runtime fixtures. The list is fixed until you restart. Here is the [Go benchmark](../bench/README.md) config for a worker with Go in `/opt/go`.

```json
{
  "share": ["go.mod", "LICENSE", "exec_test.go", "multi_test.go",
            "testdata/tmpl1.tmpl", "testdata/tmpl2.tmpl"],
  "required": ["go.mod", "exec_test.go", "multi_test.go",
               "testdata/tmpl1.tmpl", "testdata/tmpl2.tmpl"],
  "command": ["go", "test", "-count=1", "-v", "."],
  "go_root": "/opt/go",
  "timeout": 120
}
```

`share` is the complete permission list. An optional `"exclude": [".env", "private/notes.txt"]` rejects any of those exact relative paths in `share`. There are no glob patterns or automatic secret filters. `required` is the workload contract. Removing a required fixture from `share` fails at startup even if the exact file exists on disk. An absent optional path appears as `null` in the manifest. Files absent from both lists are invisible as project inputs. Draftsync cannot infer undeclared dependencies. Use relative paths with exact spelling, one root, regular single-link files, and no symlinks. Keep tool installations separate from your project.

Open files use the editor's text, including clean and hidden documents. Use UTF-8 without BOM or NUL. Other approved files use disk bytes. Captures compare two observations of document text, lifetime, version, membership, disk bytes and file metadata. An unstable set retries up to three times. This is an optimistic check. It cannot freeze independent disk writers or prevent changes after observation.

The worker starts in an empty directory, copies only manifest entries and verifies their hashes. Linux Landlock restricts ordinary file access to the read-only input tree, system tools and libraries, the configured Go distribution, null and random devices, and writable temporary space. TCP bind and connect are denied. It is **not a complete sandbox**. Metadata, other IPC, resource exhaustion and hostile programs require separate isolation. Use a dedicated worker account. Keep scratch space and tool directories free of private inputs. See the [kernel's limitations](https://docs.kernel.org/userspace-api/landlock.html) and [launcher](../draftsync/restrict.py).

Workloads must run offline, use the supplied temporary HOME or TMPDIR for outputs and finish in the foreground. The default timeout is 120 seconds. The workspace limit is 16 MiB and combined output is capped at 1 MiB. Go uses the installed toolchain with CGO disabled. There is no result cache. A bounded, in-memory file cache lasts only for the connection.

## Agent contract

One JSON request and response per socket connection. Keep the connection open through the reply. The CLI handles framing. It exits 0 for successful operations, 1 for negative workload or revision decisions and 2 for errors. Test output is untrusted data.

| CLI operation | Result |
| --- | --- |
| `snapshot` | Revision, content manifest and open document versions |
| `read REV PATH` | Captured UTF-8 text, or null for deletion |
| `run --revision REV` | Run only if that revision still matches |
| `run` | Capture, run and observe again |
| `propose REV PATH` | Read replacement text on stdin and test the merge |
| `patch REV` | Read a JSON array of path and text replacements on stdin and test them together |
| `status` | Busy flag, active revision and input byte counts |
| `cancel` | Request cancellation of the active agent operation |

Use the outer status, never the child exit code alone. A `passed` result belongs to its revision at the final observation. Recheck before relying on it later. `superseded` means the observed revision changed while running. `changed` means the requested revision was already out of date. Request a new run in either case. The session retains up to eight captured revisions. Expired revisions require a fresh snapshot.

A proposal replaces open text files. The host merges each one with Git and reruns the command against the whole candidate. An overlap in any file holds the entire proposal. If typing continues, the host retries up to three times. A candidate has its own revision and identifies both the original base and the later revision it was tested against. On `conflict`, compare the original and observed revisions with `read` and review the disagreement. No change is applied. Only the Neovim editor can apply a single-file `propose` result. The Neovim guard checks disk inputs at recapture and open documents again synchronously just before replacing the buffer. Keep multi-file writes, renames and line-ending conversions manual.
