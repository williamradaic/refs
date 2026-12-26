"""Which user of this Mac is asking?

The server listens on 127.0.0.1, which every account on the Mac can reach. Your
library is yours, so a request is answered only if the program at the other end
of the connection runs under your account (or is the system's own, root, where
the system tells us). The browser and you notice nothing.
"""

from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys

from uvicorn.protocols.http.auto import AutoHTTPProtocol


class Protocol(AutoHTTPProtocol):
    """uvicorn's own, with a place to remember things about one connection:
    `request.scope["state"]["connection"]`. (A port alone is not enough: once a
    connection closes, another account's program may get the same one.)"""

    def connection_made(self, transport) -> None:
        super().connection_made(transport)
        self.app_state = {**self.app_state, "connection": {}}


def mine(port: int, server_port: int) -> bool:
    """Is the connection from local `port` to this server from your account?
    True as well when the system does not say (it always should)."""
    uid = (_linux if sys.platform.startswith("linux") else _mac)(port, server_port)
    if uid is None and sys.platform == "darwin":
        return _lsof(port)
    return uid is None or uid in {os.getuid(), 0}


def _linux(port: int, server_port: int) -> int | None:
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name) as handle:
                next(handle)
                for line in handle:
                    parts = line.split()
                    if (int(parts[1].rsplit(":", 1)[1], 16) == port
                            and int(parts[2].rsplit(":", 1)[1], 16) == server_port):
                        return int(parts[7])
        except (OSError, StopIteration):
            continue
    return None


# macOS lists its TCP connections as a run of records, each with its length and
# kind: the socket (whose user id we want), then its buffers, then the addresses.
# This is what `netstat` reads. Some Pythons (uv's, seen on macOS 27) are shown
# only their own connections; then lsof answers. (XNU: bsd/sys/socketvar.h, bsd/netinet/in_pcb.h.)
_SOCKET, _ADDRESSES = 0x001, 0x010
_UID_AT = 64                         # so_uid in struct xsocket_n
_PORTS_AT = 16                       # inp_fport, inp_lport in struct xinpcb_n


def _mac(port: int, server_port: int) -> int | None:
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        name = b"net.inet.tcp.pcblist_n"
        size = ctypes.c_size_t(0)
        if libc.sysctlbyname(name, None, ctypes.byref(size), None, ctypes.c_size_t(0)) or not size.value:
            return None
        size = ctypes.c_size_t(size.value * 2)             # connections may open meanwhile
        buffer = ctypes.create_string_buffer(size.value)
        if libc.sysctlbyname(name, buffer, ctypes.byref(size), None, ctypes.c_size_t(0)):
            return None
        return _find(buffer.raw[:size.value], port, server_port)
    except (OSError, AttributeError, struct.error):
        return None


def _find(data: bytes, port: int, server_port: int) -> int | None:
    """The user id of the connection port -> server_port in macOS's list."""
    at = (struct.unpack_from("=I", data, 0)[0] + 7) & ~7   # past the header
    found = False
    while at + 8 <= len(data):
        length, kind = struct.unpack_from("=II", data, at)
        if length <= 24:                                   # the closing header
            break
        if kind == _ADDRESSES:                             # comes before its socket
            theirs, ours = struct.unpack_from(">HH", data, at + _PORTS_AT)
            found = ours == port and theirs == server_port
        elif kind == _SOCKET and found:
            return struct.unpack_from("=I", data, at + _UID_AT)[0]
        at += (length + 7) & ~7
    return None


def _lsof(port: int) -> bool:
    """The slow way: does a program of yours have this connection? lsof lists
    only your own programs' connections, so another account's is not found."""
    try:
        done = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-u", str(os.getuid()), f"-iTCP:{port}", "-Fn"],
                              capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return True
    # "127.0.0.1:51234->127.0.0.1:8377": the asking end, not this server's own.
    return any(line.startswith("n") and line.split("->")[0].endswith(f":{port}") for line in done.stdout.splitlines())
