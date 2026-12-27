# Draftsync for Neovim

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

When a proposal arrives, run **`:DraftsyncReview`**. Read the unified diff.
Close it with `:q` to leave the edit pending. Run **`:DraftsyncApply`** inside
the unchanged review to accept. Draftsync checks the entire shared set again.
If a document changed, ask for a fresh proposal. A successful apply leaves one
buffer edited and unsaved. Use `u` in that buffer to undo it.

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

The test uses a scripted peer to exercise late replies, closed and newly
opened buffers, a modified review, failed approvals and undo. It ends with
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
After `proposal.json` arrives, create `apply` to simulate review and acceptance.
Read `applied.json` for the result. Create `snapshot` for `buffers.json` or
`stop` to quit. Remove old acknowledgments before reusing their names. The
driver times out after 300 seconds by default (`DRAFTSYNC_TEST_TIMEOUT`).
