import socket


def bind_exclusive(port: int, host: str = "0.0.0.0") -> socket.socket:
    """Listening socket that no other process/user can share or steal.

    SO_REUSEADDR on Windows lets a second process bind the same port and steal
    connections, so with several Windows users it must not be used.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind((host, port))
        s.listen(32)
    except OSError:
        s.close()
        raise
    return s


def port_is_free(port: int, host: str = "0.0.0.0") -> bool:
    try:
        bind_exclusive(port, host).close()
        return True
    except OSError:
        return False


def find_free_port(start: int, host: str = "0.0.0.0", tries: int = 200, avoid: tuple[int, ...] = ()) -> int:
    for p in range(start, start + tries):
        if p in avoid:
            continue
        if port_is_free(p, host):
            return p
    raise OSError("Nenhuma porta livre encontrada")


def enable_keepalive(sock: socket.socket, idle_ms: int = 10_000, interval_ms: int = 3_000) -> None:
    """Detects dead links in ~25 s without ever dropping an idle but healthy session."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if hasattr(socket, "SIO_KEEPALIVE_VALS"):
            sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, idle_ms, interval_ms))
    except OSError:
        pass
