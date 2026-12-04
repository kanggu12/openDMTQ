"""A port of this computer: whether the server can have it, and which program has it already. For both command lines' start, which say it
in these words before anything is started on it. Standard library alone."""

import contextlib
import errno
import os
import re
import socket
import subprocess
import sys

WINDOWS = os.name == "nt"

# What Docker says of a port it cannot publish, by what is the matter (Docker Engine's own program, its proxy, and Docker Desktop's on
# Windows and macOS each have their words).
TAKEN = re.compile(r"port is already allocated|address already in use|only one usage of each socket address", re.I)
ABSENT = re.compile(r"cannot assign requested address|requested address is not valid in its context|can't assign requested address", re.I)
REFUSED = re.compile(r"cannot expose privileged port|bind: permission denied|forbidden by its access permissions|ports are not available", re.I)


def why_not(port, address="0.0.0.0"):
    """Why a program of this user cannot listen on the port: "taken", "denied" (the system keeps it from this user), "absent" (the address
    is none of this computer's), or "" when it can."""
    try:
        family, _, _, _, where = socket.getaddrinfo(address, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)[0]
    except (OSError, OverflowError):
        return "absent"
    with socket.socket(family, socket.SOCK_STREAM) as s:
        if WINDOWS:
            # Windows lets a second program take a port another holds unless this is set.
            s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", 0), 1)
        else:
            # As a web server listens: a connection closed a moment ago does not hold the port, a program listening there does.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(where)
        except OSError as e:
            why = {errno.EACCES: "denied", errno.EPERM: "denied", errno.EADDRNOTAVAIL: "absent"}.get(e.errno, "taken")
            if not WINDOWS or why == "absent":
                return why
            # Windows gives the same answers for a program that listens there, for a range it keeps for itself, and (for a minute) for
            # connections that were closed: the list of the listening ones tells the first, and the last is none to wait for.
            return "taken" if _windows(port) else why if why == "denied" else ""
    return ""


def holder(port):
    """The program that listens on the port, as this computer names it: "nginx (process 812)"; "" where it does not tell this user
    (another user's program, on Linux and macOS)."""
    pid, name = 0, ""
    with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
        pid, name = (_windows if WINDOWS else _macos if sys.platform == "darwin" else _linux)(port) or (0, "")
    return f"{name} (process {pid})" if name else f"process {pid}" if pid else ""


def _linux(port):
    """(the process, its name) from /proc: the listening sockets by their numbers, and whose they are among the processes this user may
    look into."""
    sockets = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        with contextlib.suppress(OSError), open(table, encoding="ascii") as f:
            for words in (line.split() for line in f.readlines()[1:]):
                # 0A: listening. The port is the local address's end, in hexadecimal; the tenth field the socket's number.
                if words[3] == "0A" and int(words[1].rsplit(":", 1)[1], 16) == port:
                    sockets.add(f"socket:[{words[9]}]")
    for pid in (p for p in os.listdir("/proc") if p.isdigit()) if sockets else ():
        # Another user's processes are not shown, and one may end while it is looked at.
        with contextlib.suppress(OSError):
            for fd in os.listdir(f"/proc/{pid}/fd"):
                with contextlib.suppress(OSError):
                    if os.readlink(f"/proc/{pid}/fd/{fd}") in sockets:
                        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
                            return int(pid), f.read().strip()
    return 0, ""


def _macos(port):
    """The same from lsof, which every Mac has: a line of the process, a line of its name."""
    r = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpc"], capture_output=True, text=True, errors="replace", timeout=20)
    found = {line[:1]: line[1:].strip() for line in reversed(r.stdout.splitlines()) if line}
    return int(found.get("p") or 0), found.get("c", "")


def _windows(port):
    """The same from Windows' tables of listening programs, which every user may read, its name where that may be asked; None where none
    listens there."""
    import ctypes
    from ctypes import wintypes
    table = ctypes.windll.iphlpapi.GetExtendedTcpTable
    # IPv4 (AF_INET) and IPv6 (AF_INET6), as a program that listens on both has its line in the second alone: how many numbers a line has,
    # and which of them are the port (the network's order of its two bytes) and the process.
    for family, line, at, owner in ((2, 6, 2, 5), (23, 14, 5, 13)):
        size = wintypes.DWORD(0)
        # The size it needs, then the table itself: the listening ones with their processes (3). Room for a few more, as programs come
        # meanwhile.
        table(None, ctypes.byref(size), False, family, 3, 0)
        size = wintypes.DWORD(size.value + 4096)
        room = ctypes.create_string_buffer(size.value)
        if table(room, ctypes.byref(size), False, family, 3, 0):
            continue
        numbers = ctypes.cast(room, ctypes.POINTER(wintypes.DWORD))
        for row in range(1, 1 + numbers[0] * line, line):
            if socket.ntohs(numbers[row + at] & 0xFFFF) == port:
                pid = int(numbers[row + owner])
                return pid, os.path.basename(program_of(pid))
    return None


@contextlib.contextmanager
def _opened(pid, rights=0x1000):
    """(Windows' own functions, a Windows process opened to be asked about), the process None when there is none, or one Windows does not
    let this user ask (a service's, or another user's). rights: PROCESS_QUERY_LIMITED_INFORMATION, the little that a program of the same
    user always allows, or more."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Handles are 64 bits: cut to 32 they name another thing.
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.OpenProcess(rights, False, pid)
    code = wintypes.DWORD()
    try:
        # One that has ended is still there while anybody holds it: 259 is what a running one answers.
        yield k32, handle if handle and k32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259 else None
    finally:
        if handle:
            k32.CloseHandle(handle)


def program_of(pid):
    """The program a Windows process runs, by its whole path, or ""."""
    import ctypes
    from ctypes import wintypes
    with _opened(pid) as (k32, handle):
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        return path.value if handle and k32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) else ""


def command_of(pid):
    """The command line a Windows process was started with, or "" where Windows does not let this user read it. It stands in the process's
    own memory, where a 64-bit Windows has it in every version (PEB, RTL_USER_PROCESS_PARAMETERS in winternl.h)."""
    import ctypes
    from ctypes import wintypes
    ask = ctypes.windll.ntdll.NtQueryInformationProcess
    ask.argtypes = [wintypes.HANDLE, wintypes.ULONG, wintypes.LPVOID, wintypes.ULONG, wintypes.LPVOID]
    # PROCESS_QUERY_INFORMATION and PROCESS_VM_READ: what reading another process takes.
    with _opened(pid, 0x410) as (k32, handle):
        # ProcessBasicInformation (0): six numbers, the second where the process's own block is.
        basic = (ctypes.c_uint64 * 6)()
        if not handle or ask(handle, 0, basic, ctypes.sizeof(basic), None) != 0:
            return ""
        k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_uint64, wintypes.LPVOID, ctypes.c_size_t, ctypes.c_void_p]

        def read(where, size):
            room, got = ctypes.create_string_buffer(size), ctypes.c_size_t(0)
            return room.raw if k32.ReadProcessMemory(handle, where, room, size, ctypes.byref(got)) and got.value == size else b""
        # What it was started with, and there the text's length in bytes and its place. (Nothing read is the number 0, where nothing is.)
        started = int.from_bytes(read(basic[1] + 0x20, 8), "little")
        length, where = (int.from_bytes(read(started + at, size), "little") for at, size in ((0x70, 2), (0x78, 8)))
        return read(where, length).decode("utf-16-le", "replace")


def words(port, why, who="", address=""):
    """What there is to say of a port the server cannot have; who: the program or container that has it, "" where it is not known."""
    if why == "absent":
        return f"this computer has no address {address}, which the server is to answer on alone (BIND_ADDRESS in .env)"
    if why == "denied":
        return f"the server may not have port {port}: the system keeps it" + (" from this user's programs (those below 1024)" if port < 1024 else "")
    return f"port {port} is taken on this computer by {who or 'another program'}"


def docker_refused(said):
    """What Docker says of a port it could not publish, as why_not() has it; "" for words of anything else."""
    for why, pattern in (("taken", TAKEN), ("absent", ABSENT), ("denied", REFUSED)):
        if pattern.search(said):
            return why
    return ""
