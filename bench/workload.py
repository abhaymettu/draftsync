"""Pinned Go workload. Preparation needs neither a network nor a Go install."""

from pathlib import Path

SOURCE = Path(__file__).with_name("upstream")
TEST = "multi_test.go"
FIRST = "testdata/tmpl1.tmpl"
SECOND = "testdata/tmpl2.tmpl"
PATHS = ("go.mod", "LICENSE", "exec_test.go", TEST, FIRST, SECOND)
COMMAND = (
    "go",
    "test",
    "-count=1",
    "-v",
    "-run",
    "^TestParse(Files|Glob)WithData$",
    ".",
)


def _replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"unexpected Go fixture, expected one {old!r}")
    return text.replace(old, new)


def prepare(root: Path) -> dict:
    """Write the saved view into a fresh directory, return unsaved editor inputs."""
    saved = {p: (SOURCE / p).read_bytes() for p in PATHS}
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("prepare requires an empty directory")
    (root / "testdata").mkdir()
    for path, data in saved.items():
        (root / path).write_bytes(data)

    def changes(x, y):
        return {
            TEST: _replace(
                saved[TEST].decode(),
                r"template1\n\ny\ntemplate2\n\nx\n",
                rf"template1\n\n{y}\ntemplate2\n\n{x}\n",
            ),
            FIRST: _replace(saved[FIRST].decode(), "}}x{{", "}}" + x + "{{"),
            SECOND: _replace(saved[SECOND].decode(), "}}y{{", "}}" + y + "{{"),
        }

    return {
        "paths": list(PATHS),
        "command": list(COMMAND),
        "vscode": changes("X", "Y"),
        "nvim": changes("NV-X", "NV-Y"),
        "mid": {FIRST: changes("X2", "Y")[FIRST]},
    }
