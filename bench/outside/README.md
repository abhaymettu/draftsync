# Two offline editor races

From the checkout root, run `python3 -B bench/outside/verify.py` on Linux with
Git and `/usr/bin/python3` 3.11+. This tests the data and merge contract alone.
It makes no claims about a particular transport or editor implementation.

`bench.outside.cases("nvim")` and `cases("vscode")` return the same two saved
trees with different edits at the same paths. Start each command in a fresh
directory containing just the approved files. Apply each mapping as full file
replacements. The saved tree and the tree with `initial` should both pass.
Overlay `during` to get a failing runtime input. Both files in `changes` are
needed to pass again. Merge each proposal against `typing` with `initial` as
the common ancestor. The result must preserve each appended comment and pass.
Use `conflict` instead of `typing` to test overlapping edits.

Each test process runs in isolated mode with site packages and bytecode writes
disabled. In the cache-free tree, Python compiles the local modules in memory
on import and runs the tests against that code. No compiler installation,
package downloads, network calls, or writes to the project are needed.

## Backup retention policy

[Tomli 2.0.1](https://github.com/hukkin/tomli/tree/36ef51d6a5a55e0eca077b58695390d041061bd4)
supplies the unmodified Python files from `src/tomli/`, relocated to
`tomli/tomli/`, plus `tests/__init__.py`, `tests/test_error.py` and the
[MIT license](tomli/LICENSE). The upstream tests import the vendored parser.

The local scenario extends TOML with integer durations. Neovim starts with
hours and adds minutes. VS Code starts with days and adds hours. The lexer
recognizes the new suffix and the parser converts it to seconds. The backup
policy must always decode to exactly one and two days in seconds. The test
also checks rejection of unknown suffixes. These syntax extensions are
specific to the fixture.

## QR symbol generation

[python-qrcode 8.2](https://github.com/lincolnloop/python-qrcode/tree/3704f57a1107dbf553a50f5b531da3859abe19cf)
supplies the unmodified Python files under `qr/qrcode/`, at their original
package paths. Its [license and attribution](qr/LICENSE) have one trailing
space removed. The fixture uses the matrix API without an image backend.

The local scenario accepts JSON string aliases for a data mode and mask.
The two editors use different naming conventions. The runtime input switches
from byte data with mask 5 to numeric data with mask 2. The tests compare
every module of the resulting version 1-M symbol with an independent
reference by hashing 21 rows of ASCII 0s and 1s, each terminated by LF.

The two expected SHA-256 digests in `qr/check.py` come directly from
[Segno 1.6.6 reference matrices](https://github.com/heuer/segno/tree/9b67a3f2914be966c35dd8f00bef19d01b9ec68e/tests/ref_matrix)
`iso-fig-1.txt` and `iso-i2.txt`, in that order. The corresponding
[encoder tests](https://github.com/heuer/segno/blob/9b67a3f2914be966c35dd8f00bef19d01b9ec68e/tests/test_encoder.py#L1041-L1067)
specify the input strings and masks. Only the digests are used here.
