"""Listas de servidores DNS que se pueden descargar desde la aplicación.

Fuente: la página «Known DNS Providers» de AdGuard, una lista de proveedores conocidos
mantenida a mano y actualizada con frecuencia. Es la única fuente mantenida que da las IPs
de DNS normal (UDP/53); otras como la de DNSCrypt solo traen DoH/DNSCrypt, y las listas
de «resolvers abiertos» (public-dns.info) son routers domésticos mal configurados.

La lista no tiene licencia, así que se descarga al usarla y no se copia al repositorio.
No depende de la interfaz gráfica.
"""
from __future__ import annotations

import ipaddress
import re
import urllib.request
from dataclasses import dataclass

ADGUARD_URL = (
    "https://raw.githubusercontent.com/AdguardTeam/KnowledgeBaseDNS/"
    "master/docs/general/dns-providers.md"
)
ADGUARD_PAGE = "https://adguard-dns.io/kb/general/dns-providers/"
DOWNLOAD_TIMEOUT = 15.0
# La página pesa unos 200 kB; un límite evita descargar algo absurdo si cambia la URL.
MAX_DOWNLOAD_BYTES = 5 * 1024 * 1024

# Secciones de nivel 2 de la página.
SECTIONS = {
    "public anycast resolvers": "Global",
    "regional resolvers": "Regional",
    "small personal resolvers": "Personal",
}

# Palabras del nombre del proveedor o de la variante que indican si filtra. Se miran
# primero las de «sin filtro», porque «Non-filtering» o «Unsecured» contienen las otras.
UNFILTERED_WORDS = ("unfilter", "non-filter", "no filter", "nofilter", "unsecured", "uncensored")
FILTERED_WORDS = (
    "family", "adult", "kid", "child", "malware", "secur", "protect", "block", "filter",
    "threat", "safe", "strict", "shield", "bypass",
)


@dataclass
class Candidate:
    provider: str
    variant: str
    address: str
    section: str
    # True si filtra (bloqueo de anuncios, malware, contenido adulto…), False si no,
    # None si el nombre no lo deja claro.
    filtered: bool | None

    @property
    def name(self) -> str:
        if self.variant and self.variant != self.provider:
            return f"{self.provider} – {self.variant}"
        return self.provider


def _clean_heading(text: str) -> str:
    """Quita el formato Markdown de un título: enlaces, negritas y código."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return text.replace("**", "").replace("`", "").strip()


def classify_filtering(provider: str, variant: str) -> bool | None:
    text = f"{provider} {variant}".lower()
    if any(word in text for word in UNFILTERED_WORDS):
        return False
    if any(word in text for word in FILTERED_WORDS):
        return True
    return None


def parse_adguard_providers(markdown: str) -> list[Candidate]:
    """Saca los servidores de DNS normal por IPv4 de la página de AdGuard.

    Cada proveedor es un título `###`, cada variante (con filtro, sin filtro…) un `####`,
    y las direcciones están en filas de tabla `| DNS, IPv4 | `1.2.3.4` and `5.6.7.8` |`.
    Las filas de DoH, DoT, DNSCrypt e IPv6 se ignoran. Sin duplicados.
    """
    candidates: list[Candidate] = []
    seen: set[str] = set()
    section = provider = variant = ""
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("#### "):
            variant = _clean_heading(stripped[5:])
        elif stripped.startswith("### "):
            provider, variant = _clean_heading(stripped[4:]), ""
        elif stripped.startswith("## "):
            title = _clean_heading(stripped[3:])
            section = SECTIONS.get(title.lower(), title)
            provider = variant = ""
        elif stripped.startswith("|") and provider:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) < 2 or re.sub(r"\s+", " ", cells[0]).lower() != "dns, ipv4":
                continue
            for token in re.findall(r"`([^`]+)`", cells[1]):
                try:
                    ip = ipaddress.ip_address(token.strip())
                except ValueError:
                    continue
                if ip.version != 4 or not ip.is_global or str(ip) in seen:
                    continue
                seen.add(str(ip))
                candidates.append(Candidate(
                    provider, variant, str(ip), section, classify_filtering(provider, variant)
                ))
    return candidates


def fetch_adguard_providers(timeout: float = DOWNLOAD_TIMEOUT) -> list[Candidate]:
    """Descarga y analiza la lista de AdGuard.

    Lanza OSError si falla la descarga y ValueError si la página no tiene el formato
    esperado (por ejemplo, porque AdGuard la ha reorganizado).
    """
    request = urllib.request.Request(ADGUARD_URL, headers={"User-Agent": "DNSBenchmark"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ValueError("La lista descargada es demasiado grande")
    candidates = parse_adguard_providers(data.decode("utf-8", errors="replace"))
    if not candidates:
        raise ValueError("No se ha encontrado ningún servidor: puede que AdGuard haya cambiado "
                         "el formato de la página")
    return candidates
