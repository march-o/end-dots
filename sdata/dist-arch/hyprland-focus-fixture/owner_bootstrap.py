#!/usr/bin/python3
"""One-shot private capability handoff in start-hyprland's child."""
from array import array
import os
from pathlib import Path
import socket
import struct
import sys


READY = b"focus-owner-bootstrap-v1"
HANDOFF = b"native-focus-descriptors-v1"
CREDENTIALS = struct.Struct("=iII")
CAPABILITY_KEYS = (
    "HYPR_FOCUS_FIXTURE_REQUEST", "HYPR_FOCUS_FIXTURE_RECEIPT",
    "HYPR_PENDING_FIXTURE_SOCKET", "HYPR_PENDING_FIXTURE_PIDFD",
)
LEASE_KEY = "HYPR_PENDING_FIXTURE_LEASE_PIDFD"


def in_fixture():
    return Path("/work").is_mount() and not Path("/run/user").exists()


def credentials(ancillary):
    records = [CREDENTIALS.unpack(data) for level, kind, data in ancillary
               if (level, kind) == (socket.SOL_SOCKET, socket.SCM_CREDENTIALS) and len(data) == CREDENTIALS.size]
    return records[0] if len(records) == 1 else None


def handoff(endpoint, watchdog_pid, descriptors):
    """The controller gives capabilities only to the actual watchdog child."""
    endpoint.settimeout(4)
    endpoint.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    packet, ancillary, flags, _ = endpoint.recvmsg(len(READY), socket.CMSG_SPACE(CREDENTIALS.size))
    identity = credentials(ancillary)
    if packet != READY or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or not identity:
        raise RuntimeError("invalid private compositor bootstrap")
    child_pid, uid, _ = identity
    stat = Path(f"/proc/{child_pid}/stat").read_text().rsplit(") ", 1)[1].split()
    if uid != os.getuid() or int(stat[1]) != watchdog_pid:
        raise RuntimeError("bootstrap sender is not the designated watchdog child")
    rights = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array("i", descriptors))]
    if endpoint.sendmsg([HANDOFF], rights) != len(HANDOFF):
        raise RuntimeError("incomplete private descriptor handoff")
    return child_pid


def receive(endpoint, controller_pid, count):
    """The child validates the launcher PID/UID and consumes its only boot packet."""
    endpoint.settimeout(2)
    endpoint.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    endpoint.sendall(READY)
    capacity = socket.CMSG_SPACE(CREDENTIALS.size) + socket.CMSG_SPACE(count * array("i").itemsize)
    packet, ancillary, flags, _ = endpoint.recvmsg(len(HANDOFF), capacity, socket.MSG_CMSG_CLOEXEC)
    fds = array("i")
    for level, kind, data in ancillary:
        if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
            fds.frombytes(data[:len(data) // fds.itemsize * fds.itemsize])
    identity = credentials(ancillary)
    if (packet == HANDOFF and not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) and
            identity and identity[:2] == (controller_pid, os.getuid()) and len(fds) == count):
        return fds
    for fd in fds:
        os.close(fd)
    return ()


def close_boot(endpoint):
    # The watchdog retains a duplicate of the rendezvous only. Shut down the
    # endpoint itself so the duplicate cannot authorize a recovery child.
    try:
        endpoint.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    endpoint.close()


def start(argv):
    if not in_fixture():
        raise RuntimeError("owner launch rehearsal requires the private fixture")
    env = os.environ.copy()
    fd = int(env.pop("HYPR_OWNER_FIXTURE_BOOT_FD"))
    controller = int(env.pop("HYPR_OWNER_FIXTURE_CONTROLLER"))
    candidate = Path(env.pop("HYPR_OWNER_FIXTURE_CONFIG"))
    login_path = env.pop("HYPR_OWNER_FIXTURE_SDDM_PATH", None)
    if login_path is not None:
        env["PATH"] = login_path
        # start-hyprland resolves Hyprland on PATH for its version probe too.
        # Release only this child's copy of the rendezvous for that probe.
        if argv == ["--version-json"]:
            try:
                os.close(fd)
            except OSError:
                pass
            env.pop("HYPR_PENDING_FIXTURE_OWNER", None)
            os.execve("/usr/bin/Hyprland", ["Hyprland", *argv], env)
        if "--config" not in argv:
            argv += ["--config", str(candidate.parent / "stock-hyprland.lua")]
    opt_in = "--safe-mode" not in argv and "--locked" not in argv
    assert "--config" in argv and candidate.parent == Path(env["XDG_RUNTIME_DIR"])
    stock = argv.index("--config") + 1
    assert Path(argv[stock]).parent == candidate.parent and candidate != Path(argv[stock])
    keys = (*CAPABILITY_KEYS, LEASE_KEY) if login_path is not None else CAPABILITY_KEYS
    endpoint = socket.socket(fileno=fd)
    try:
        fds = receive(endpoint, controller, len(keys)) if opt_in else ()
    except (OSError, EOFError):
        fds = ()
    finally:
        close_boot(endpoint)
    if fds:
        for key, capability in zip(keys, fds, strict=True):
            os.set_inheritable(capability, True)
            env[key] = str(capability)
        argv[stock] = str(candidate)
        print("Owner bootstrap accepted one authenticated descriptor handoff.", flush=True)
    else:
        env.pop("HYPR_PENDING_FIXTURE_OWNER", None)
        print("Owner bootstrap unavailable; starting the stock private profile.", flush=True)
    os.execve("/usr/bin/Hyprland", ["Hyprland", *argv], env)


def withdraw(fd):
    if not in_fixture() or sys.stdin.buffer.read(9) != b"withdraw\n":
        raise RuntimeError("independent fixture withdrawal requires explicit confirmation")
    with socket.socket(fileno=fd) as endpoint:
        endpoint.shutdown(socket.SHUT_RDWR)
    print("Independent process withdrew the publisher endpoint.", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--withdraw":
        withdraw(int(sys.argv[2]))
    else:
        start(sys.argv[1:])
