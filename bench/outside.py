"""Pinned, offline workloads. The only mutable inputs are full UTF-8 file texts."""

import json
from pathlib import Path


def _saved(project, paths):
    root = Path(__file__).with_name("outside") / project
    return {path: (root / path).read_bytes().decode() for path in paths}


def _replace(source, anchor, replacement):
    if source.count(anchor) != 1:
        raise ValueError(f"expected one upstream occurrence of {anchor!r}")
    return source.replace(anchor, replacement)


def _case(name, saved, runtime, first, later, original, proposal, competing):
    return {
        "name": name,
        "saved": saved,
        "initial": {**original, runtime: first},
        "during": {runtime: later},
        "changes": proposal,
        "typing": {
            path: text + "\n# Keep the original numeric API for old configurations.\n"
            for path, text in original.items()
        },
        "conflict": competing,
        "command": ["/usr/bin/python3", "-ISB", "check.py"],
    }


def _retention(nvim):
    parser, grammar = "tomli/_parser.py", "tomli/_re.py"
    saved = _saved("tomli", [
        "LICENSE", "check.py", "retention.toml", "tests/__init__.py", "tests/test_error.py",
        "tomli/__init__.py", "tomli/_types.py", parser, grammar,
    ])

    def source(units):
        regex = '|'.join(units)
        return {
            grammar: _replace(
                saved[grammar], "RE_NUMBER = re.compile(",
                f'RE_DURATION = re.compile(r"([0-9]+)({regex})\\b")\nRE_NUMBER = re.compile(',
            ),
            parser: _replace(
                saved[parser], '    # Integers and "normal" floats.',
                '    from ._re import RE_DURATION\n'
                '    duration = RE_DURATION.match(src, pos)\n'
                '    if duration:\n'
                f'        seconds = {units!r}\n'
                '        count, unit = duration.groups()\n'
                '        return duration.end(), int(count) * seconds[unit]\n\n'
                '    # Integers and "normal" floats.',
            ),
        }

    def policy(unit, scale):
        count = 86400 // scale
        return f"[backups]\nkeep = [{count}{unit}, {2 * count}{unit}]\n"

    old, new = (("hr", 3600), ("min", 60)) if nvim else (("d", 86400), ("h", 3600))
    return _case(
        "tomli", saved, "retention.toml", policy(*old), policy(*new),
        source(dict([old])), source(dict([old, new])),
        {grammar: source(dict([old, ("sec", 1)]))[grammar]},
    )


def _symbol(nvim):
    main, util = "qrcode/main.py", "qrcode/util.py"
    saved = _saved("qr", [
        "LICENSE", "check.py", "symbol.json", "qrcode/__init__.py", main, util,
        "qrcode/LUT.py", "qrcode/base.py", "qrcode/constants.py", "qrcode/exceptions.py",
        "qrcode/compat/__init__.py", "qrcode/compat/png.py", "qrcode/image/__init__.py",
        "qrcode/image/base.py", "qrcode/image/pure.py", "qrcode/image/styles/__init__.py",
        "qrcode/image/styles/moduledrawers/__init__.py", "qrcode/image/styles/moduledrawers/base.py",
    ])

    def source(masks, modes):
        return {
            main: _replace(
                saved[main], "        _check_mask_pattern(pattern)",
                f"        pattern = {masks!r}.get(pattern, pattern)\n"
                "        _check_mask_pattern(pattern)",
            ),
            util: _replace(
                saved[util], "            self.mode = mode\n",
                f"            mode = {modes!r}.get(mode, mode)\n"
                "            self.mode = mode\n",
            ),
        }

    def spec(text, mode, mask):
        return json.dumps({"data": text, "mode": mode, "mask": mask}) + "\n"

    byte, number, five, two = (
        ("byte", "number", "mask-5", "mask-2") if nvim
        else ("BYTE", "NUMERIC", "101", "010")
    )
    return _case(
        "qrcode", saved, "symbol.json",
        spec("QR Code Symbol", byte, five), spec("01234567", number, two),
        source({five: 5}, {byte: 4}), source({five: 5, two: 2}, {byte: 4, number: 1}),
        {main: source({five: 5, "auto": None}, {byte: 4})[main]},
    )


def cases(editor):
    """Return independent scenarios for 'nvim'/'neovim' and 'vscode'."""
    editor = editor.lower()
    if editor not in ("nvim", "neovim", "vscode"):
        raise ValueError(f"unknown editor: {editor!r}")
    nvim = editor != "vscode"
    return [_retention(nvim), _symbol(nvim)]
