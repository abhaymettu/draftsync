"""Immutable input identity. No workspace traversal or implicit dependencies."""

import hashlib
import json
import os
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 16 << 20
LINE_LIMIT = MAX_BYTES * 7


def line(obj):
    return (
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        + "\n"
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(path):
    if (
        not isinstance(path, str)
        or "\\" in path
        or "\0" in path
        or any(part in ("", ".", "..", ".git") for part in path.split("/"))
    ):
        raise ValueError(f"invalid shared path {path!r}")
    return path


def read_disk(root, name):
    """Open relative to pinned directories. A symlink anywhere fails closed."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(root, flags | os.O_DIRECTORY)
    try:
        parts = validate(name).split("/")
        for i, part in enumerate(parts):
            new = os.open(
                part, flags | (os.O_DIRECTORY if i < len(parts) - 1 else 0), dir_fd=fd
            )
            os.close(fd)
            fd = new
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError(f"{name}: expected a regular file with one link")
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(MAX_BYTES + 1)

        def stamp(s):
            return (s.st_dev, s.st_ino, s.st_ctime_ns, s.st_mtime_ns, s.st_size)

        if stamp(before) != stamp(os.fstat(fd)):
            raise ValueError(f"{name}: changing on disk")
        if len(data) > MAX_BYTES:
            raise ValueError(f"{name}: too large")
        return data, stamp(before)
    except FileNotFoundError:
        return None, None
    finally:
        os.close(fd)


def utf8(text):
    if not isinstance(text, str) or text.startswith("\ufeff") or "\0" in text:
        raise ValueError("expected plain UTF-8 text without BOM")
    return text.encode()


@dataclass(frozen=True)
class Snapshot:
    revision: str
    files: dict
    manifest: dict
    versions: dict

    @classmethod
    def create(cls, files, versions, context):
        if sum(len(b) for b in files.values() if b is not None) > MAX_BYTES:
            raise ValueError("working set exceeds 16 MiB")
        manifest = {p: digest(b) if b is not None else None for p, b in files.items()}
        return cls(
            digest(line([context, manifest, versions])), files, manifest, versions
        )

    def candidate(self, changes):
        return self.create(
            {**self.files, **{p: utf8(text) for p, text in changes.items()}},
            self.versions,
            [self.revision, "candidate"],
        )


def check_inputs(config):
    paths = config["share"]
    required = config["required"]
    if (
        not isinstance(paths, list)
        or not isinstance(required, list)
        or not paths
        or not required
    ):
        raise ValueError("share and required must be nonempty path lists")
    if len({validate(p) for p in paths}) != len(paths):
        raise ValueError("duplicate path")
    excluded = config.get("exclude", [])
    if not isinstance(excluded, list):
        raise ValueError("exclude must be a list of exact paths")
    if set(map(validate, excluded)).intersection(paths):
        raise ValueError("an excluded file is in the shared set")
    if not isinstance(config.get("reconnect", False), bool):
        raise ValueError("reconnect must be boolean")
    missing = set(map(validate, required)) - set(paths)
    if missing:
        raise ValueError("incomplete input (not shared): " + ", ".join(sorted(missing)))
    argv = config["command"]
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(a, str) for a in argv)
    ):
        raise ValueError("expected command argument array")
    return sorted(paths)


async def capture(root, config, session, request):
    paths = check_inputs(config)

    async def editor():
        reply = await request("capture", paths=paths)
        if not reply["buffers"].keys() <= set(paths):
            raise ValueError("unexpected editor path")
        return reply["buffers"]

    def disk():
        result = {}
        size = 0
        for p in paths:
            data, stamp = read_disk(root, p)
            size += len(data or b"")
            if size > MAX_BYTES:
                raise ValueError("disk inputs exceed 16 MiB")
            result[p] = data, stamp
        return result

    for _ in range(3):
        opened = await editor()
        saved = disk()
        if opened != await editor() or saved != disk():
            continue
        files = {p: data for p, (data, _) in saved.items()}
        versions = {}
        for p, buf in opened.items():
            if not isinstance(buf["version"], str) or not buf["version"]:
                raise ValueError(f"{p}: missing editor identity")
            versions[p] = buf["version"]
            files[p] = utf8(buf["text"])
        missing = [p for p in config["required"] if files[p] is None]
        if missing:
            raise ValueError("incomplete input (missing): " + ", ".join(missing))
        return Snapshot.create(
            files, versions, [session, config, {p: s for p, (_, s) in saved.items()}]
        )
    raise ValueError("workspace changed during capture, retry")


def reconcile(old, latest, replacement):
    if old is None or latest is None:
        return None
    proposed = utf8(replacement)
    if old == latest or proposed == latest:
        return replacement
    if old == proposed:
        return latest.decode()
    with tempfile.TemporaryDirectory() as folder:
        for name, data in zip(("current", "base", "proposal"), (latest, old, proposed)):
            (Path(folder) / name).write_bytes(data)
        result = subprocess.run(
            ["git", "merge-file", "-p", "current", "base", "proposal"],
            cwd=folder,
            capture_output=True,
            env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1"},
        )
        if 1 <= result.returncode <= 127:
            return None
        if result.returncode:
            raise RuntimeError(f"git merge-file failed (exit {result.returncode})")
        return result.stdout.decode()
