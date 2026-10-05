"""Lista predefinida de servidores DNS públicos y utilidades para listas de servidores."""
from __future__ import annotations

import ipaddress
import re
import sys

from .engine import parse_address

# Servidores relevantes para España: resolvers públicos con nodos en Europa/España
# y los de los principales operadores españoles.
PUBLIC_SERVERS = [
    # --- Públicos sin filtro ---
    ("Google", "8.8.8.8"),
    ("Google", "8.8.4.4"),
    ("Cloudflare", "1.1.1.1"),
    ("Cloudflare", "1.0.0.1"),
    ("Quad9 sin filtro", "9.9.9.10"),
    ("Quad9 sin filtro", "149.112.112.10"),
    ("DNS4EU sin filtro", "86.54.11.100"),
    ("DNS4EU sin filtro", "86.54.11.200"),
    ("AdGuard sin filtro", "94.140.14.140"),
    ("AdGuard sin filtro", "94.140.14.141"),
    ("Control D sin filtro", "76.76.2.0"),
    ("Control D sin filtro", "76.76.10.0"),
    ("OpenDNS", "208.67.222.222"),
    ("OpenDNS", "208.67.220.220"),
    # --- Con bloqueo de malware y phishing ---
    ("Quad9", "9.9.9.9"),
    ("Quad9", "149.112.112.112"),
    ("Quad9 ECS", "9.9.9.11"),
    ("Cloudflare Malware", "1.1.1.2"),
    ("DNS4EU Protective", "86.54.11.1"),
    ("DNS4EU Protective", "86.54.11.201"),
    ("CleanBrowsing Security", "185.228.168.9"),
    ("CleanBrowsing Security", "185.228.169.9"),
    # --- Con bloqueo de publicidad ---
    ("AdGuard", "94.140.14.14"),
    ("AdGuard", "94.140.15.15"),
    ("DNS4EU Ad-block", "86.54.11.13"),
    ("DNS4EU Ad-block", "86.54.11.213"),
    # --- Control parental ---
    ("Cloudflare Family", "1.1.1.3"),
    ("Cloudflare Family", "1.0.0.3"),
    ("AdGuard Family", "94.140.14.15"),
    ("AdGuard Family", "94.140.15.16"),
    ("OpenDNS FamilyShield", "208.67.222.123"),
    ("OpenDNS FamilyShield", "208.67.220.123"),
    ("CleanBrowsing Family", "185.228.168.168"),
    ("CleanBrowsing Family", "185.228.169.168"),
    ("DNS4EU Child", "86.54.11.12"),
    ("DNS4EU Child", "86.54.11.212"),
    # --- Operadores españoles: normalmente solo responden a sus propios clientes ---
    ("Movistar", "80.58.61.250"),
    ("Movistar", "80.58.61.254"),
    ("Orange / Jazztel", "62.36.225.150"),
    ("Orange / Jazztel", "62.37.228.20"),
    ("Vodafone", "212.166.132.96"),
    ("Vodafone", "212.73.32.3"),
    ("Vodafone Ono", "62.42.230.24"),
    ("Vodafone Ono", "62.42.63.52"),
    ("MásMóvil / Yoigo", "212.230.135.1"),
    ("MásMóvil / Yoigo", "212.230.135.2"),
    ("Euskaltel", "212.55.8.132"),
    ("Euskaltel", "212.55.8.133"),
    # --- IPv6 ---
    ("Google IPv6", "2001:4860:4860::8888"),
    ("Cloudflare IPv6", "2606:4700:4700::1111"),
]


def _windows_dns_servers() -> list[str]:
    """DNS de los adaptadores de red activos y con puerta de enlace (API de Windows).

    Se evita leer el registro (lo que hace dnspython) porque conserva servidores de
    adaptadores desconectados o eliminados, como VPN o redes antiguas.
    """
    import ctypes

    class SOCKET_ADDRESS(ctypes.Structure):
        _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]

    class IP_ADAPTER_DNS_SERVER_ADDRESS(ctypes.Structure):
        pass

    IP_ADAPTER_DNS_SERVER_ADDRESS._fields_ = [
        ("Length", ctypes.c_ulong),
        ("Reserved", ctypes.c_ulong),
        ("Next", ctypes.POINTER(IP_ADAPTER_DNS_SERVER_ADDRESS)),
        ("Address", SOCKET_ADDRESS),
    ]

    class IP_ADAPTER_ADDRESSES(ctypes.Structure):
        pass

    # Solo se declaran los campos hasta FirstGatewayAddress, que son los que se usan.
    IP_ADAPTER_ADDRESSES._fields_ = [
        ("Length", ctypes.c_ulong),
        ("IfIndex", ctypes.c_ulong),
        ("Next", ctypes.POINTER(IP_ADAPTER_ADDRESSES)),
        ("AdapterName", ctypes.c_char_p),
        ("FirstUnicastAddress", ctypes.c_void_p),
        ("FirstAnycastAddress", ctypes.c_void_p),
        ("FirstMulticastAddress", ctypes.c_void_p),
        ("FirstDnsServerAddress", ctypes.POINTER(IP_ADAPTER_DNS_SERVER_ADDRESS)),
        ("DnsSuffix", ctypes.c_wchar_p),
        ("Description", ctypes.c_wchar_p),
        ("FriendlyName", ctypes.c_wchar_p),
        ("PhysicalAddress", ctypes.c_ubyte * 8),
        ("PhysicalAddressLength", ctypes.c_ulong),
        ("Flags", ctypes.c_ulong),
        ("Mtu", ctypes.c_ulong),
        ("IfType", ctypes.c_ulong),
        ("OperStatus", ctypes.c_int),
        ("Ipv6IfIndex", ctypes.c_ulong),
        ("ZoneIndices", ctypes.c_ulong * 16),
        ("FirstPrefix", ctypes.c_void_p),
        ("TransmitLinkSpeed", ctypes.c_uint64),
        ("ReceiveLinkSpeed", ctypes.c_uint64),
        ("FirstWinsServerAddress", ctypes.c_void_p),
        ("FirstGatewayAddress", ctypes.c_void_p),
    ]

    AF_UNSPEC, AF_INET, AF_INET6 = 0, 2, 23
    GAA_FLAGS = 0x1 | 0x2 | 0x4 | 0x80  # sin unicast/anycast/multicast, con gateways
    ERROR_BUFFER_OVERFLOW = 111
    IF_OPER_STATUS_UP = 1
    IF_TYPE_SOFTWARE_LOOPBACK = 24

    get_adapters = ctypes.windll.iphlpapi.GetAdaptersAddresses
    size = ctypes.c_ulong(16 * 1024)
    while True:
        buffer = ctypes.create_string_buffer(size.value)
        ret = get_adapters(AF_UNSPEC, GAA_FLAGS, None, buffer, ctypes.byref(size))
        if ret != ERROR_BUFFER_OVERFLOW:
            break
    if ret != 0:
        raise OSError(ret, "GetAdaptersAddresses ha fallado")

    servers = []
    adapter = ctypes.cast(buffer, ctypes.POINTER(IP_ADAPTER_ADDRESSES))
    while adapter:
        a = adapter.contents
        if (
            a.OperStatus == IF_OPER_STATUS_UP
            and a.IfType != IF_TYPE_SOFTWARE_LOOPBACK
            and a.FirstGatewayAddress
        ):
            dns_server = a.FirstDnsServerAddress
            while dns_server:
                sock = dns_server.contents.Address
                raw = ctypes.string_at(sock.lpSockaddr, sock.iSockaddrLength)
                family = int.from_bytes(raw[0:2], "little")
                if family == AF_INET:
                    servers.append(str(ipaddress.IPv4Address(raw[4:8])))
                elif family == AF_INET6:
                    servers.append(str(ipaddress.IPv6Address(raw[8:24])))
                dns_server = dns_server.contents.Next
        adapter = a.Next
    return servers


def _system_addresses() -> list[str]:
    if sys.platform == "win32":
        try:
            return _windows_dns_servers()
        except Exception:
            pass
    try:
        import dns.resolver

        return [str(ns) for ns in dns.resolver.Resolver().nameservers]
    except Exception:
        return []


def system_servers() -> list[tuple[str, str]]:
    """Servidores DNS que el sistema operativo está usando ahora mismo."""
    known = {address: name for name, address in PUBLIC_SERVERS}
    servers, seen = [], set()
    for text in _system_addresses():
        address = parse_address(text)
        if not address or address in seen:
            continue
        ip = ipaddress.ip_address(address)
        # Las de enlace local necesitan indicar la interfaz para poder consultarlas, y
        # fec0::/10 son direcciones obsoletas que Windows pone por defecto en IPv6.
        if ip.is_link_local or (ip.version == 6 and ip.is_site_local):
            continue
        seen.add(address)
        name = f"{known[address]} (sistema)" if address in known else "Sistema"
        servers.append((name, address))
    return servers


def _is_system_entry(server: dict) -> bool:
    # Las listas guardadas por versiones anteriores no tienen la marca "system".
    return server.get("system", False) or server.get("name", "").startswith("Sistema (actual)")


def with_current_system_servers(servers: list[dict]) -> list[dict]:
    """Sustituye las entradas del sistema de una lista por los DNS actuales.

    Así, si cambia la configuración de red, la lista guardada no se queda desfasada.
    """
    previous_state = {s["address"]: s.get("enabled", True) for s in servers}
    system = [
        {"name": name, "address": address, "enabled": previous_state.get(address, True), "system": True}
        for name, address in system_servers()
    ]
    system_addresses = {s["address"] for s in system}
    rest = [s for s in servers if not _is_system_entry(s) and s["address"] not in system_addresses]
    return system + rest


def default_server_list() -> list[dict]:
    """Servidores del sistema seguidos de los públicos, sin duplicados."""
    public = [
        # Los IPv6 vienen desmarcados: muchas conexiones no tienen IPv6.
        {"name": name, "address": address, "enabled": ":" not in address}
        for name, address in PUBLIC_SERVERS
    ]
    return with_current_system_servers(public)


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
