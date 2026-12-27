<a name="draftsync-for-vs-code"></a>

# Unsaved for VS Code

Share the open versions of files in one trusted POSIX folder. The Python host owns the file list, disk reads, consistency checks and execution. No npm install or compilation is needed.

1. Put the trusted `draftsync` executable on PATH outside the project. Prepare an absolute path to a trusted host config outside the workspace.
2. Load this directory in the VS Code desktop extension development host. For example, from the repository root run `code --extensionDevelopmentPath="$PWD/editors/vscode" /absolute/path/to/fixture`.
3. Run **Unsaved: Start** and enter the config path. Click **Unsaved** in the status bar or run **Unsaved: Copy Socket**. Use that socket with the CLI, for example `draftsync --socket /path/to/agent.sock snapshot`.
4. Run **Unsaved: Review Staged Proposal** to compare open buffers with proposed text. Both sides are read-only snapshots. **Unsaved: Stop** ends the session.

Change lists open in the Changes editor with one diff per path, even if only one file still differs. Unsaved checks the shared open buffers before and after opening the view. If you keep typing, run review again. Ask for a fresh proposal if a shared buffer changed. For a single-file proposal, the diff title flags a changed document version and lets you compare the newer buffer to the original proposal.

Start ignores command arguments and workspace settings. Capture uses exact workspace-relative paths for open file documents, including hidden and clean buffers. Open files through the same workspace path, without aliases. The extension sends VS Code's text with its current line endings. It rejects ambiguous matches, non-UTF-8 encodings, BOMs, NULs and unpaired surrogates. It never saves or applies changes. VS Code cannot atomically verify the entire working set while applying an edit.

## Test on Linux

Use the desktop executable from an extracted VS Code archive, Node.js, Xvfb and xauth. Run from the repository root.

```sh
export CODE=/absolute/path/to/VSCode-linux-x64/code
bash editors/vscode/test/run.sh
```

The test uses an isolated VS Code profile, virtual display and protocol fixture. It checks both panes for each path, superseded reviews, hidden and clean buffers, reopened documents, CRLF, invalid input, a stale single-file diff and host shutdown. Success prints `Draftsync VS Code integration passed`.

For a real host on PATH, supply four absolute paths. Use **only a trusted disposable fixture**. The test runner disables Chromium sandboxing and workspace trust prompts, rejects a local `.vscode` directory and uses a fresh profile with auto-save off. It makes unsaved edits and discards them at exit.

```sh
bash editors/vscode/test/run.sh "$ROOT" "$CONFIG" "$INITIAL" "$CONTROL"
```

Start with an empty private control directory outside the fixture. The initial JSON object maps relative file names to full text. Wait for `ready.json` with the host's socket and editor name. Rename a JSON object of further edits to `edit.json` in that directory. Each acknowledgement, `edited-1.json`, `edited-2.json` and so on, contains the resulting text of every edited buffer. The runner also replaces `edited.json`. Wait for one acknowledgement before sending the next edit.

Touch `snapshot` for `buffers.json`. After `proposal.json` arrives, touch `review` to open the diff. Read `reviewed.json` for `{"paths":["a","b"]}` in proposal order or `{"error":"…"}` if review failed. Remove old responses before reusing file names. Touch `stop` and wait for exit. On failure check `error.txt` and the runner output. The session timeout defaults to 300 seconds and can be set with `DRAFTSYNC_TEST_TIMEOUT`.
