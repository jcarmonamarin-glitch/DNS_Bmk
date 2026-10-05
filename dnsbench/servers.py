"""Lista predefinida de servidores DNS públicos y utilidades para listas de servidores."""
from __future__ import annotations

import re

from .engine import parse_address

PUBLIC_SERVERS = [
    ("Google", "8.8.8.8"),
    ("Google", "8.8.4.4"),
    ("Cloudflare", "1.1.1.1"),
    ("Cloudflare", "1.0.0.1"),
    ("Cloudflare Family", "1.1.1.3"),
    ("Quad9", "9.9.9.9"),
    ("Quad9", "149.112.112.112"),
    ("OpenDNS", "208.67.222.222"),
    ("OpenDNS", "208.67.220.220"),
    ("AdGuard", "94.140.14.14"),
    ("AdGuard", "94.140.15.15"),
    ("CleanBrowsing", "185.228.168.9"),
    ("Comodo Secure", "8.26.56.26"),
    ("Comodo Secure", "8.20.247.20"),
    ("Control D", "76.76.2.0"),
    ("Yandex", "77.88.8.8"),
    ("Google IPv6", "2001:4860:4860::8888"),
    ("Cloudflare IPv6", "2606:4700:4700::1111"),
]


def system_servers() -> list[tuple[str, str]]:
    """Servidores DNS configurados actualmente en el sistema operativo."""
    try:
        import dns.resolver

        nameservers = dns.resolver.Resolver().nameservers
    except Exception:
        return []
    servers = []
    for ns in nameservers:
        address = parse_address(str(ns))
        if address:
            servers.append(("Sistema (actual)", address))
    return servers


def default_server_list() -> list[dict]:
    """Servidores del sistema seguidos de los públicos, sin duplicados."""
    seen = set()
    servers = []
    for name, address in system_servers() + PUBLIC_SERVERS:
        if address not in seen:
            seen.add(address)
            # Los IPv6 vienen desmarcados: muchas conexiones no tienen IPv6.
            enabled = ":" not in address or name.startswith("Sistema")
            servers.append({"name": name, "address": address, "enabled": enabled})
    return servers


def parse_server_lines(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """Interpreta texto con un servidor por línea: una IP y, opcionalmente, un nombre.

    Admite formatos como "1.1.1.1", "1.1.1.1 Cloudflare" o "Cloudflare, 1.1.1.1".
    Devuelve (servidores válidos, líneas no reconocidas).
    """
    servers, invalid = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tokens = [t for t in re.split(r"[\s,;]+", line) if t]
        for idx, token in enumerate(tokens):
            address = parse_address(token)
            if address:
                name = " ".join(tokens[:idx] + tokens[idx + 1:]) or address
                servers.append((name, address))
                break
        else:
            invalid.append(line)
    return servers, invalid
