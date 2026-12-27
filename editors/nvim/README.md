<a name="draftsync-for-neovim"></a>

# Unsaved for Neovim

With Neovim 0.11+ and `draftsync` on your PATH, add this directory to your
runtime in `init.lua` and restart Neovim.

```lua
vim.opt.runtimepath:prepend(vim.fn.expand("~/code/draftsync/editors/nvim"))
```

Start in the project root. Choose a trusted [host configuration](../../docs/session.md#configure-your-own-project)
outside the project. The plugin never starts a host on its own.

```vim
:DraftsyncStart /home/me/.config/draftsync/demo.json
```

The ready message gives the session socket. Pass it to your agent or use
`draftsync --socket /path/from/the/message snapshot`. Keep the socket private.
Each capture includes all loaded buffers on the host's shared path list,
including hidden and clean buffers. The host supplies disk inputs separately.

When a proposal arrives, run **`:DraftsyncReview`**. Close the review with `:q`.

- **Change lists** appear together as unified diffs with workspace-relative
  paths. This snapshot is read-only. Neovim cannot apply every change as one
  guarded edit, so **`:DraftsyncApply`** refuses the whole proposal. Review
  checks the shared open buffers before and after opening the split. If you
  keep typing, run review again. Ask for a fresh proposal if a buffer changed.
  A list stays read-only even when only one file still differs.
- **A single-file proposal** can be accepted with **`:DraftsyncApply`** inside
  the unchanged review. Unsaved checks the entire shared set again.
  A successful apply leaves one buffer edited and unsaved. Use `u` in that
  buffer to undo it.

**`:DraftsyncStop`** ends the session. Changing directories leaves a running
session rooted at its original location.

Only plain UTF-8 text without BOM or NUL is supported. Capture preserves LF,
CRLF and missing final newlines. Apply declines line-ending conversions since
Neovim undo cannot restore option changes.

## Headless tests

Run from the repository root with Python 3 and Neovim on PATH.

```sh
nvim --headless -u NONE -i NONE -n -l editors/nvim/tests/test.lua
```

The test uses a scripted peer to exercise multi-file diffs, a change while
the split opens, late replies, closed and newly opened buffers, a modified
review, failed approvals and undo. It ends with
`Draftsync Neovim integration passed`.

For live tests with the installed host, use absolute paths to a disposable
project, trusted config, initial edits and an empty private control directory
outside the project.

```sh
nvim --headless -u NONE -i NONE -n -l editors/nvim/tests/session.lua \
  "$ROOT" "$CONFIG" "$INITIAL" "$CONTROL"
```

Initial edits are a JSON object mapping relative paths to full buffer text.
Wait for `ready.json` in the control directory. Atomically rename another such
object to `edit.json` during a run. Each change produces a snapshot in
`edited-1.json`, `edited-2.json` and so on, with the latest in `edited.json`.
After `proposal.json` arrives, create `review` to open the diff. Read
`reviewed.json` for `{"paths":["a","b"]}` in proposal order or `{"error":"…"}`
if review failed. For a single file, create `apply` to simulate review and
acceptance. Read `applied.json` for the result. Create `snapshot` for `buffers.json` or
`stop` to quit. Remove old acknowledgments before reusing their names. The
driver times out after 300 seconds by default (`DRAFTSYNC_TEST_TIMEOUT`).
