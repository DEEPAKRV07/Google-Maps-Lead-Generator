import ipaddress
import socket
from urllib.parse import urlsplit


def public_url(url: str) -> bool:
    try:
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.port not in (None, 80, 443):
            return False
        addresses = socket.getaddrinfo(u.hostname, None)
        return bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses)
    except (ValueError, OSError):
        return False
