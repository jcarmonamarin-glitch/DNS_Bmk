"""Motor de pruebas: mide la latencia cacheada y no cacheada de cada servidor DNS.

No depende de la interfaz gráfica; informa del avance mediante callbacks.
"""
from __future__ import annotations

import ipaddress
import random
import statistics
import string
import time
from dataclasses import dataclass, field
from typing import Callable

import dns.exception
import dns.message
import dns.query
import dns.rcode
import dns.rdatatype

# Dominios muy populares. Antes de medir se consultan una vez para asegurar que
# están en la caché del servidor; después cada consulta debería responderse
# directamente desde la caché.
CACHED_DOMAINS = [
    "google.com",
    "youtube.com",
    "facebook.com",
    "wikipedia.org",
    "amazon.com",
    "microsoft.com",
    "apple.com",
    "netflix.com",
    "instagram.com",
    "linkedin.com",
]

# Zonas sobre las que se generan subdominios aleatorios. Como el nombre no existe
# en la caché, el servidor tiene que preguntar al servidor autoritativo de la
# zona, lo que mide su rendimiento real de resolución.
UNCACHED_ZONES = [
    "google.com",
    "amazon.com",
    "facebook.com",
    "yahoo.com",
]

# Un servidor que no responde a este número de consultas iniciales seguidas se
# marca como inaccesible y se excluye del resto de la prueba.
DEAD_AFTER_FAILURES = 3


class Status:
    PENDING = "Pendiente"
    TESTING = "Probando"
    DONE = "Completado"
    DEAD = "Sin respuesta"
    CANCELLED = "Cancelado"


def parse_address(text: str) -> str | None:
    """Devuelve la IP normalizada (v4 o v6) o None si el texto no es una IP válida."""
    try:
        return str(ipaddress.ip_address(text.strip().strip("[]")))
    except ValueError:
        return None


def timed_query(address: str, qname: str, timeout: float) -> float | None:
    """Consulta el registro A de qname y devuelve el tiempo en ms, o None si falla."""
    query = dns.message.make_query(qname, dns.rdatatype.A)
    start = time.perf_counter()
    try:
        response = dns.query.udp(query, address, timeout=timeout)
    except (dns.exception.DNSException, OSError, ValueError):
        return None
    elapsed_ms = (time.perf_counter() - start) * 1000
    # NXDOMAIN es la respuesta esperada para los subdominios aleatorios.
    if response.rcode() not in (dns.rcode.NOERROR, dns.rcode.NXDOMAIN):
        return None
    return elapsed_ms


def random_label(length: int = 12) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=length))


@dataclass
class TimingStats:
    samples: list[float] = field(default_factory=list)
    sent: int = 0

    def add(self, ms: float | None) -> None:
        self.sent += 1
        if ms is not None:
            self.samples.append(ms)

    def summary(self) -> dict:
        s = self.samples
        return {
            "mean": statistics.fmean(s) if s else None,
            "min": min(s) if s else None,
            "max": max(s) if s else None,
            "stdev": statistics.stdev(s) if len(s) > 1 else None,
            "received": len(s),
            "sent": self.sent,
        }


@dataclass
class ServerResult:
    name: str
    address: str
    status: str = Status.PENDING
    cached: TimingStats = field(default_factory=TimingStats)
    uncached: TimingStats = field(default_factory=TimingStats)

    def summary(self) -> dict:
        """Copia inmutable de los resultados, segura para pasar a otro hilo."""
        sent = self.cached.sent + self.uncached.sent
        received = len(self.cached.samples) + len(self.uncached.samples)
        return {
            "name": self.name,
            "address": self.address,
            "status": self.status,
            "cached": self.cached.summary(),
            "uncached": self.uncached.summary(),
            "reliability": received / sent * 100 if sent else None,
        }


class Benchmark:
    """Ejecuta la prueba de forma secuencial.

    Las rondas se intercalan entre servidores (en orden aleatorio en cada ronda)
    para que una congestión puntual de la red no penalice solo a uno de ellos.
    """

    def __init__(
        self,
        servers: list[tuple[str, str]],
        queries: int = 20,
        timeout: float = 2.0,
        on_update: Callable[[int, ServerResult], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ):
        self.results = [ServerResult(name, address) for name, address in servers]
        self.queries = queries
        self.timeout = timeout
        self._on_update = on_update or (lambda i, r: None)
        self._on_progress = on_progress or (lambda done, total: None)
        self._stopped = False
        self._done = 0
        # Un paso de preparación por servidor más un paso por ronda.
        self._total = len(self.results) * (1 + queries)

    def stop(self) -> None:
        self._stopped = True

    def run(self) -> list[ServerResult]:
        alive = self._prepare_servers()

        for round_no in range(self.queries):
            if self._stopped:
                break
            random.shuffle(alive)
            for i in alive:
                if self._stopped:
                    break
                result = self.results[i]
                cached_name = CACHED_DOMAINS[round_no % len(CACHED_DOMAINS)]
                uncached_name = f"{random_label()}.{random.choice(UNCACHED_ZONES)}"
                result.cached.add(timed_query(result.address, cached_name, self.timeout))
                result.uncached.add(timed_query(result.address, uncached_name, self.timeout))
                self._on_update(i, result)
                self._step()

        for i, result in enumerate(self.results):
            if result.status in (Status.PENDING, Status.TESTING):
                result.status = Status.CANCELLED if self._stopped else Status.DONE
                self._on_update(i, result)
        return self.results

    def _prepare_servers(self) -> list[int]:
        """Comprueba que cada servidor responde y precarga su caché.

        Devuelve los índices de los servidores accesibles.
        """
        alive = []
        for i, result in enumerate(self.results):
            if self._stopped:
                break
            result.status = Status.TESTING
            self._on_update(i, result)
            reachable = self._prime_cache(result.address)
            if self._stopped:
                break
            if reachable:
                alive.append(i)
            else:
                result.status = Status.DEAD
                self._on_update(i, result)
                self._step(self.queries)  # no participará en las rondas
            self._step()
        return alive

    def _prime_cache(self, address: str) -> bool:
        answered = False
        for n, domain in enumerate(CACHED_DOMAINS):
            if self._stopped:
                break
            if timed_query(address, domain, self.timeout) is not None:
                answered = True
            elif not answered and n + 1 >= DEAD_AFTER_FAILURES:
                return False
        return answered

    def _step(self, count: int = 1) -> None:
        self._done += count
        self._on_progress(self._done, self._total)
