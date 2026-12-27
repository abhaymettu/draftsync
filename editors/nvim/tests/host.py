#!/usr/bin/env python3
"""Deterministic peer for exercising races that a real host tries to prevent."""

import json
import os
import sys
from pathlib import Path


def send(**obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def request(op, **values):
    send(op=op, id=481, **values)
    reply = json.loads(input())
    assert reply["id"] == 481, reply
    return reply


assert sys.argv[1:] == ["host", str(Path.cwd().parent / "config file")]
assert os.environ["DRAFTSYNC_EDITOR"] == "nvim"
paths = ["alpha", "β", "absent"]
send(event="ready", socket="test.sock")
assert request("capture", paths=["absent"])["buffers"] == {}
captured = request("capture", paths=paths)["buffers"]
send(
    event="proposal",
    token="multi",
    changes=[
        dict(path="alpha", text="proposed 🌙\r\n", version=captured["alpha"]["version"]),
        dict(path="β", text="new β\n", version=captured["β"]["version"]),
    ],
)
# The client must not send an acceptance or change either target.
after = request("capture", paths=paths)["buffers"]
assert after["alpha"] == captured["alpha"]
assert after["β"]["text"] == captured["β"]["text"]
assert after["β"]["version"] != captured["β"]["version"]
send(event="recaptured")
for case in ("unsolicited", "busy", "different", "edited", "opened", "closed", "ok"):
    buffers = request("capture", paths=paths)["buffers"]
    assert set(buffers) == {"alpha", "β"}, buffers
    assert buffers["alpha"]["text"] == "unsaved 🌙\r\n"
    versions = {p: b["version"] for p, b in buffers.items()}
    # Larger than a pipe buffer, forcing fragmented NDJSON callbacks.
    proposal = dict(token=case, path="alpha", text="✨" * 32000 + "\r\n")
    if case != "unsolicited":
        send(event="proposal", version=versions["alpha"], **proposal)
        assert json.loads(input()) == dict(op="accept", token=case)
    if case == "busy":
        send(event="error", error="session busy")
        continue
    if case == "different":
        proposal["text"] = "not what you reviewed\r\n"
    if case in ("edited", "opened", "closed"):
        send(event=case)
    reply = request("apply", paths=paths, versions=versions, **proposal)
    if case == "ok":
        assert reply.get("applied"), reply
        assert "error" in request("apply", paths=paths, versions=versions, **proposal)
    else:
        assert "error" in reply, reply
    send(event="reset")
send(event="done")
assert sys.stdin.readline() == ""  # :DraftsyncStop closes stdin.
