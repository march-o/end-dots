#!/usr/bin/python3
"""Write a bounded, single-use record at the stock SDDM Zsh login hook."""
import ctypes
import errno
import json
import os
from pathlib import Path
import stat
import sys
import time


OWNER = 1000
RUNTIME = Path(f"/run/user/{OWNER}")
DIRECTORY = "focus-login-observer"
LOGIN = b"/usr/bin/zsh\0--login\0/usr/share/sddm/scripts/wayland-session\0/usr/bin/start-hyprland\0"
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
MAX_ARM_NS = 120_000_000_000


def parent_and_uid(path):
    status = path.joinpath("status").read_text().splitlines()
    fields = dict(row.split(":", 1) for row in status if ":" in row)
    return int(fields["PPid"]), tuple(map(int, fields["Uid"].split()))


def stock_login(shell, timeout_pid, proc=Path("/proc")):
    if shell <= 1 or timeout_pid <= 1:
        return None
    timeout = proc / str(timeout_pid)
    if timeout.joinpath("exe").readlink() != Path("/usr/bin/timeout") or parent_and_uid(timeout) != (shell, (OWNER,) * 4):
        return None
    launcher = proc / str(shell)
    if launcher.joinpath("exe").readlink() != Path("/usr/bin/zsh"):
        return None
    with launcher.joinpath("cmdline").open("rb") as command:
        if command.read(len(LOGIN) + 1) != LOGIN:
            return None
    helper, uid = parent_and_uid(launcher)
    if uid != (OWNER,) * 4 or helper <= 1:
        return None
    helper_proc = proc / str(helper)
    if helper_proc.joinpath("comm").read_text().strip() != "sddm-helper" or parent_and_uid(helper_proc)[1] != (0,) * 4:
        return None
    return helper


def mode_is(fd, kind, mode):
    entry = os.fstat(fd)
    return entry.st_uid == OWNER and kind(entry.st_mode) and stat.S_IMODE(entry.st_mode) == mode


def sample(shell, helper, entry_ns):
    library = ctypes.CDLL("libsystemd.so.0")
    free = ctypes.CDLL(None).free
    free.argtypes = [ctypes.c_void_p]
    free.restype = None

    def string(name, argument, argument_type):
        call = getattr(library, name)
        call.argtypes = [argument_type, ctypes.POINTER(ctypes.c_char_p)]
        result = ctypes.c_char_p()
        rc = call(argument, ctypes.byref(result))
        if rc < 0:
            return {"errno": -rc}
        try:
            return result.value.decode(errors="replace")[:128] if result.value else None
        finally:
            free(result)

    shell_session = string("sd_pid_get_session", shell, ctypes.c_int)
    helper_session = string("sd_pid_get_session", helper, ctypes.c_int)
    pam_id = os.environ.get("XDG_SESSION_ID")
    if pam_id and (len(pam_id) > 64 or not pam_id.isascii() or not pam_id.isalnum()):
        pam_id = None
    record = {
        "hook_boottime_ns": entry_ns,
        "launcher_pid": shell, "helper_pid": helper, "pam_session_id": pam_id,
        "launcher_logind_session": shell_session, "helper_logind_session": helper_session,
    }
    if isinstance(shell_session, str):
        session = shell_session.encode()
        record["session"] = {
            field: string("sd_session_get_" + field, session, ctypes.c_char_p)
            for field in ("service", "seat", "type", "class", "state")
        }
        for field in ("active", "remote"):
            call = getattr(library, "sd_session_is_" + field)
            call.argtypes = [ctypes.c_char_p]
            rc = call(session)
            record["session"][field] = {"errno": -rc} if rc < 0 else bool(rc)
        uid = ctypes.c_uint()
        get_uid = library.sd_session_get_uid
        get_uid.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint)]
        rc = get_uid(session, ctypes.byref(uid))
        record["session"]["uid"] = {"errno": -rc} if rc < 0 else uid.value
    record["sample_boottime_ns"] = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
    return record


def observe(shell, timeout_pid, entry_ns, runtime=RUNTIME):
    helper = stock_login(shell, timeout_pid)
    if helper is None:
        return
    root = os.open(runtime, DIRECTORY_FLAGS)
    try:
        if not mode_is(root, stat.S_ISDIR, 0o700):
            return
        folder = os.open(DIRECTORY, DIRECTORY_FLAGS, dir_fd=root)
        try:
            if not mode_is(folder, stat.S_ISDIR, 0o700):
                return
            with os.fdopen(os.open("arm", READ_FLAGS, dir_fd=folder), "rb") as arm:
                if not mode_is(arm.fileno(), stat.S_ISREG, 0o600):
                    return
                contents = arm.read(32)
                if not contents.endswith(b"\n") or not contents[:-1].isdigit():
                    return
                expires = int(contents)
            if not 0 < expires - entry_ns <= MAX_ARM_NS:
                return
            # Exclusive creation consumes the only slot, including on interruption.
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open("receipt.json", flags, 0o600, dir_fd=folder), "wb") as receipt:
                os.unlink("arm", dir_fd=folder)
                result = json.dumps(sample(shell, helper, entry_ns), sort_keys=True).encode() + b"\n"
                receipt.write(result)
        finally:
            os.close(folder)
    finally:
        os.close(root)


if __name__ == "__main__":
    if os.getuid() == OWNER and len(sys.argv) == 2:
        try:
            observe(int(sys.argv[1]), os.getppid(), time.clock_gettime_ns(time.CLOCK_BOOTTIME))
        except (OSError, ValueError, KeyError) as error:
            if isinstance(error, OSError) and error.errno == errno.EEXIST:
                sys.exit(0)
            sys.exit(1)
