"""Linux command launcher, invoked in a fresh isolated Python process."""

import ctypes as c
import os
import platform
import sys


def restrict(root, scratch):
    if sys.platform != "linux" or platform.machine() not in ("x86_64", "aarch64"):
        raise RuntimeError("worker requires Linux x86-64 or arm64 with Landlock ABI 4+")
    libc = c.CDLL(None, use_errno=True)

    def check(result):
        if result < 0:
            err = c.get_errno()
            raise OSError(err, os.strerror(err))
        return result

    # linux/landlock.h, ABI 4: all filesystem operations and TCP bind/connect.
    if libc.syscall(444, 0, 0, 1) < 4:
        raise RuntimeError("Landlock ABI 4+ is required")
    full = (1 << 15) - 1
    read = 1 | 4 | 8  # execute, read file, list directory
    rules = (c.c_uint64 * 2)(full, 3)
    fd = check(libc.syscall(444, c.byref(rules), c.sizeof(rules), 0))

    def allow(path, rights):
        obj = os.open(path, os.O_PATH | os.O_CLOEXEC)
        try:
            rule = (c.c_uint64 * 2)(rights, obj)
            check(libc.syscall(445, fd, 1, c.byref(rule), 0))
        finally:
            os.close(obj)

    for path in (
        root,
        "/bin",
        "/usr/bin",
        "/usr/lib",
        "/lib",
        "/lib64",
        "/usr/lib64",
        os.getenv("GOROOT"),
    ):
        if path and os.path.isdir(path):
            allow(path, read)
    allow(scratch, full)
    allow("/dev/null", 2 | 4)
    allow("/dev/urandom", 4)
    check(libc.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
    check(libc.syscall(446, fd, 0))
    os.close(fd)


if __name__ == "__main__":
    restrict(".", os.environ["HOME"])
    os.execvp(sys.argv[1], sys.argv[1:])
