import socket


def probe_online(host: str, port: int, timeout: float = 1.2) -> bool:
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.close()
        return True
    except (OSError, socket.timeout):
        return False