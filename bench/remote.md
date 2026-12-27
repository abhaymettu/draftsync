# Four working sets over SSH

The [fixtures](outside/README.md) use the Tomli 2.0.1 parser and python-qrcode 8.2. In both, two unsaved Python files implement a feature and a third unsaved file exercises it at runtime. The saved tests still pass. VS Code and Neovim use different edits at the same paths. Python compiles the source in memory on import. The checks include upstream parser tests and QR symbol matrices from independent reference data.

Each [recorded trace](remote.jsonl) starts with a new worker on a separate Linux machine. The client ran desktop VS Code or headless Neovim. OpenSSH ran over a command tunnel into a disposable Agent37 sandbox with a loopback SSH server, no public listener and outbound networking disabled after provisioning. The runner used Python 3.11.2, Linux 7.0.0-38-generic and Landlock ABI 8. We installed the worker modules and used a small entry point calling the same `worker()` function. The client and harness ran on Linux 6.8.

## Which result belongs to the editor?

In all four runs, the [driver](remote.py) checked every completed attempt against a fresh full copy made independently from the specified edits. Each file digest, process exit and ordered test verdict had to match. Timing text and traceback paths can differ. The `tree` field in the recording hashes the sorted path-to-SHA-256 map. Revision IDs also include session and editor state, so they change between runs.

- Each initial pass became obsolete when the runtime input changed during a separate delayed run. The earlier process exited zero. Its verdict was `superseded`. A pinned request refused the new revision. The rerun failed.
- In another active run, the harness edited the buffers and stopped the dedicated SSH multiplexing master after the worker acknowledged launch. The opt-in retry sent the entire latest set on a new connection and passed. The lost result is unknown. This tests a closed stream. Other network failures can time out.
- Two disjoint edits during a proposed fix invalidated the first candidate. Draftsync merged both comments, reran the command and staged the new candidate. Both editors opened a read-only review. An overlapping edit then prevented a fresh review and held the whole proposal for conflict. No file was applied.
- An open dirty `.env`, an excluded note and another unnamed disk file were absent from the shared inputs. Agent reads were refused. Linux file access watches on these three decoys reported no reads between setup and teardown. Each workload checked that the files were absent. The harness checked saved bytes and final editor contents separately. These are checks on named fixtures with trusted commands. See the [isolation limits](../docs/session.md#configure-your-own-project).

## What did the alternatives cost?

The [controls](controls.py) get the same explicit capture and post-run revision check, plus their own Git three-way merge. The local editor runner writes a full isolated tree. The SSH save runner writes only changed whole files, compressed together, into a persistent remote copy. The rsync runner sends only changed paths with checksum comparison, delta transfer and compression over SSH. It skips rsync if nothing changed. Both remote controls reuse an open test channel. None needs to save the user's buffers.

All three controls agreed on the test outcomes, rejected a pass after typing, preserved both comments on a rerun and held the conflict. They had the same decoy watches and manifest comparisons. Their typing barrier is after materialization and before launching the test. Draftsync's separate race uses a delay inside the running command. Only Draftsync was tested across a dropped SSH connection. We did not measure Mutagen or an editor marketplace plugin.

| Patch | Draftsync | rsync | Save | Local |
| --- | ---: | ---: | ---: | ---: |
| Neovim Tomli | 195 / 1505 | 1,067 / 7062 | 6,905 / 1327 | 0 / 141 |
| Neovim QR | 204 / 1526 | 972 / 6763 | 8,773 / 1134 | 0 / 361 |
| VS Code Tomli | 194 / 1484 | 1,064 / 5834 | 6,905 / 1222 | 0 / 151 |
| VS Code QR | 211 / 1481 | 979 / 6036 | 8,776 / 1333 | 0 / 219 |

Each cell is **outbound application bytes / elapsed milliseconds** for the two-file fix after the runtime change failed. One observation per cell. We ran the methods serially. The [data](remote.jsonl) also include the first upload, unchanged run and runtime edit. No intentional delays in those four phases. The delayed race and recovery have separate records.

Draftsync counts a compressed binary request including metadata. The save runner counts a length-prefixed compressed JSON request. The rsync runner adds its reported total bytes sent to the test request. These exclude replies, SSH overhead, provisioning, control script installation, editor-local traffic and oracle work. Local runs send zero remote bytes. Times cover the local agent request through the returned decision, including capture, transfer, command and revision checks. Controls read each approved path through the socket and start their test channel before timing. Draftsync includes worker startup on the first request and a launch acknowledgment. The proxy and SSH channel setup dominate some samples. None of these times estimates general network performance.

The save runner sent fewer bytes than Draftsync on every initial upload, unchanged request and small runtime edit. Draftsync sent fewer on all four two-file fixes and on each four-request sequence taken together. The local runner was fastest for each fix. Saving compressed replacements over SSH also finished sooner than Draftsync on every fix here. A single changed span per path favors small, clustered edits. Changes at opposite ends of a file can send almost all of it.

## Reproduce

Use a disposable Linux editor machine with Git, rsync, OpenSSH, `/usr/bin/python3` 3.11+, [Neovim](../editors/nvim/README.md) and [VS Code with Xvfb](../editors/vscode/README.md#test-on-linux). The test driver runs extensions and changes buffers. Install this release on both machines as in the [session guide](../docs/session.md). Use a dedicated trusted SSH alias named `draftsync-lab` with noninteractive authentication and a private, unique multiplexing socket. Install rsync and Python at the same paths on the worker. Use a disposable account. The controls run the checked-in fixtures directly outside Draftsync's restrictions.

Configure the alias with `ControlMaster auto`, `ControlPersist 60` and a unique `ControlPath` under a private directory. The cut helper **disconnects every channel on that master**. Keep unrelated sessions off it. Set `CODE` to the editor executable and run from the checkout.

```sh
out=$(mktemp -d)
printf '%s\n' '#!/bin/sh' 'exec ssh -O exit draftsync-lab' > "$out/cut"
chmod 700 "$out/cut"
python3 -m bench.remote "$out/trials" --ssh draftsync-lab --cut "$out/cut"
python3 -m bench.remote "$out/controls" --ssh draftsync-lab --compare
python3 -m bench.report "$out/trials" "$out/controls" > "$out/results.jsonl"
```

Expect four lines ending in `disk unchanged, excluded reads 0` from each editor driver command and 124 JSON lines from the [report](report.py). Keep raw logs private. They include complete test output. To try one case, pass `--case tomli --editor nvim` to each driver and inspect the two logs directly. The report expects all four traces including a cut.
