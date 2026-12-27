"""One independently compressed frame per message. No state across connections."""

import json
import struct
import zlib

from .model import LINE_LIMIT, MAX_BYTES, digest, line, validate


def pack(message, payload=b""):
    data = zlib.compress(line(message) + payload, 3)
    if len(data) > LINE_LIMIT:
        raise ValueError("oversized worker frame")
    return struct.pack("!I", len(data)) + data


def size(header):
    (n,) = struct.unpack("!I", header)
    if not 0 < n <= LINE_LIMIT:
        raise ValueError("invalid worker frame size (check worker version)")
    return n


def unpack(data):
    stream = zlib.decompressobj()
    raw = stream.decompress(data, LINE_LIMIT)
    meta, separator, payload = raw.partition(b"\n")
    if not stream.eof or stream.unused_data or not separator:
        raise ValueError("invalid worker frame")
    return json.loads(meta), payload


def common(a, b, reverse=False):
    """Find a byte boundary in C-level comparisons, including across UTF-8 edits."""
    lo, hi = 0, min(len(a), len(b))
    while lo < hi:
        n = (lo + hi + 1) // 2
        part = slice(-n, None) if reverse else slice(n)
        if a[part] == b[part]:
            lo = n
        else:
            hi = n - 1
    return lo


def encode(snap, previous, settings):
    delta, payload = {}, bytearray()
    for path, data in snap.files.items():
        if path in previous and data == previous[path]:
            continue
        if data is None:
            delta[path] = None
            continue
        old = previous.get(path) or b""
        left = common(old, data)
        right = common(old[left:], data[left:], True)
        chunk = data[left : len(data) - right]
        delta[path] = [left, right, len(chunk)]
        payload.extend(chunk)
    meta = dict(revision=snap.revision, tree=digest(line(snap.manifest)), delta=delta)
    if not previous:
        meta["settings"] = settings
    return pack(meta, payload), len(payload)


def restore(meta, payload, previous):
    files = previous.copy()
    offset = 0
    total = sum(len(b or b"") for p, b in previous.items() if p not in meta["delta"])
    for name, splice in meta["delta"].items():
        validate(name)
        if previous and name not in previous:
            raise ValueError("path set changed")
        if splice is None:
            files[name] = None
            continue
        left, right, n = splice
        old = previous.get(name) or b""
        total += left + right + n
        if (
            min(splice) < 0
            or left + right > len(old)
            or offset + n > len(payload)
            or total > MAX_BYTES
        ):
            raise ValueError("invalid file delta")
        files[name] = (
            old[:left] + payload[offset : offset + n] + old[len(old) - right :]
        )
        offset += n
    manifest = {
        p: digest(data) if data is not None else None for p, data in files.items()
    }
    if offset != len(payload) or digest(line(manifest)) != meta["tree"]:
        raise ValueError("input manifest mismatch")
    return files, manifest
