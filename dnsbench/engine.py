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


# Recomendación: servidores con menos fiabilidad que esta quedan descartados, porque
# una consulta perdida cuesta segundos y pesa más que cualquier diferencia en ms.
MIN_RELIABILITY = 95.0
# Peso de la latencia cacheada frente a la no cacheada. La mayoría de las consultas
# reales se responden desde la caché, pero un fallo de caché es mucho más caro.
CACHED_WEIGHT = 0.6


def recommend(summaries: list[dict], count: int = 3) -> list[int]:
    """Índices de los servidores más recomendados, del mejor al peor.

    Cada latencia media se divide por la del mejor servidor de la prueba, de modo
    que la no cacheada (con valores mucho mayores) no domine solo por su escala.
    """
    candidates = [
        i
        for i, s in enumerate(summaries)
        if s["cached"]["mean"] is not None
        and s["uncached"]["mean"] is not None
        and (s["reliability"] or 0) >= MIN_RELIABILITY
    ]
    if not candidates:
        return []
    best_cached = min(summaries[i]["cached"]["mean"] for i in candidates)
    best_uncached = min(summaries[i]["uncached"]["mean"] for i in candidates)

    def score(i: int) -> float:
        s = summaries[i]
        return (
            CACHED_WEIGHT * s["cached"]["mean"] / best_cached
            + (1 - CACHED_WEIGHT) * s["uncached"]["mean"] / best_uncached
        )

    return sorted(candidates, key=score)[:count]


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


def check_server(address: str, timeout: float, attempts: int = 2) -> float | None:
    """Comprobación rápida de que el servidor responde a consultas DNS.

    Se usa una consulta DNS y no un ping ICMP: muchos servidores DNS no responden
    al ping, y responder al ping no garantiza que resuelvan nombres.
    Devuelve el tiempo de la primera respuesta en ms, o None si no responde.
    """
    for _ in range(attempts):
        ms = timed_query(address, CACHED_DOMAINS[0], timeout)
        if ms is not None:
            return ms
    return None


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
