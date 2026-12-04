#!/usr/bin/python3
"""Private rehearsal of one-shot SDDM admission and out-of-session withdrawal."""
import json
import os
from pathlib import Path
import signal
import socket
import stat
import sys
import time

from owner_bootstrap import in_fixture


SDDM_ARGV = [b"/usr/bin/zsh", b"--login", b"/usr/share/sddm/scripts/wayland-session", b"/usr/bin/start-hyprland"]
INTENT = "guarded-focus-profile-fixture-v1"


def private_dir(directory):
    entry = directory.stat(follow_symlinks=False)
    return stat.S_ISDIR(entry.st_mode) and entry.st_uid == os.getuid() and stat.S_IMODE(entry.st_mode) == 0o700


def read_private(directory, name):
    if not private_dir(directory):
        raise ValueError("private owner directory required")
    fd = os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as file:
        entry = os.fstat(file.fileno())
        if not stat.S_ISREG(entry.st_mode) or entry.st_uid != os.getuid() or stat.S_IMODE(entry.st_mode) != 0o600:
            raise ValueError("private owner record required")
        return json.loads(file.read(1024)), entry


def write_private(path, data):
    if not private_dir(path.parent):
        raise ValueError("private owner directory required")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(data, file)


def admit():
    login = Path(f"/proc/{os.getppid()}/cmdline").read_bytes().split(b"\0")[:-1]
    if (login != SDDM_ARGV or os.getuid() != 1000 or os.environ.get("XDG_SESSION_TYPE") != "wayland" or
            os.environ.get("XDG_SESSION_ID") != "isolated-focus-fixture"):
        return 1
    directory = Path(os.environ["XDG_RUNTIME_DIR"]) / "focus-owner"
    try:
        record, original = read_private(directory, "arm")
        expires = record.get("expires_ns")
        if (record.get("intent") != INTENT or record.get("uid") != os.getuid() or type(expires) is not int or
                not 0 < expires - time.monotonic_ns() <= 120_000_000_000):
            return 1
        claimed = directory / f"consumed-{os.getppid()}"
        os.rename(directory / "arm", claimed)
        accepted = claimed.stat(follow_symlinks=False)
        return 0 if (accepted.st_dev, accepted.st_ino) == (original.st_dev, original.st_ino) else 1
    except (OSError, ValueError):
        return 1


def start_ticks(pid):
    tokens = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
    return int(tokens[19])


def lease(fd, record):
    requested = False

    def request(_signal, _frame):
        nonlocal requested
        requested = True

    signal.signal(signal.SIGUSR1, request)
    signal.signal(signal.SIGTERM, request)
    write_private(record, {"pid": os.getpid(), "start_ticks": start_ticks(os.getpid()), "intent": INTENT})
    # Wait using a signal set so a withdrawal just before the wait cannot be lost.
    signals = {signal.SIGUSR1, signal.SIGTERM}
    signal.pthread_sigmask(signal.SIG_BLOCK, signals)
    if not requested:
        signal.sigwait(signals)
    with socket.socket(fileno=fd) as endpoint:
        endpoint.shutdown(socket.SHUT_RDWR)
    print("Owner withdrawal process closed the publisher channel.", flush=True)


def withdraw(record):
    identity, _ = read_private(record.parent, record.name)
    pid = identity.get("pid")
    if type(pid) is not int or pid <= 1 or identity.get("intent") != INTENT:
        raise ValueError("invalid withdrawal record")
    handle = os.pidfd_open(pid)
    try:
        command = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1]
        if (Path(f"/proc/{pid}").stat().st_uid != os.getuid() or
                start_ticks(pid) != identity.get("start_ticks") or
                len(command) != 5 or command[1:3] != [b"/source/sddm_profile.py", b"--lease"] or
                command[4] != os.fsencode(record)):
            raise ValueError("withdrawal target is not the recorded owner lease process")
        signal.pidfd_send_signal(handle, signal.SIGUSR1)
    finally:
        os.close(handle)
    print("Independent owner command signalled only the pidfd-verified withdrawal process.", flush=True)


def main():
    if not in_fixture():
        raise RuntimeError("SDDM profile rehearsal requires the private fixture")
    if sys.argv[1:] == ["--admit"]:
        return admit()
    if len(sys.argv) == 4 and sys.argv[1] == "--lease":
        lease(int(sys.argv[2]), Path(sys.argv[3]))
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--withdraw":
        withdraw(Path(sys.argv[2]))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
