# SPDX-License-Identifier: AGPL-3.0-only
"""On-demand, IPv4 loopback only, per-user launchd listener for the Mac."""
import ctypes as ct
import socket
import threading
import time
from http.server import ThreadingHTTPServer


class LocalServer(ThreadingHTTPServer):
    daemon_threads = False
    def get_request(self):
        client, addr = super().get_request()
        client.settimeout(60)
        return client, addr


def run(port, bridge, handler):
    native = ct.CDLL(None)
    fds = ct.POINTER(ct.c_int)()
    count = ct.c_size_t()
    if native.launch_activate_socket(b"Bridge", ct.byref(fds), ct.byref(count)) or count.value != 1:
        raise RuntimeError("Expected one launchd socket")
    sock = socket.socket(fileno=fds[0])
    native.free(fds)
    addr = ("127.0.0.1", port)
    if sock.getsockname() != addr:
        sock.close()
        raise RuntimeError("Wrong local bridge address")
    with LocalServer(addr, handler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = sock
        server.server_name, server.server_port = addr
        server.timeout = 120
        while True:
            start = time.monotonic()
            server.handle_request()
            if time.monotonic() - start >= server.timeout and not bridge.job_lock.locked():
                if bridge.pending is None or time.time() - bridge.pending.created > 1800:
                    return
