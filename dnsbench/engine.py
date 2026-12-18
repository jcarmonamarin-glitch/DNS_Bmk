"""Motor de pruebas: mide el rendimiento de cada servidor DNS desde el equipo del usuario.

Para cada servidor se miden tres tipos de consulta (como *DNS Benchmark* de GRC):

- **Cacheada**: dominios populares que el servidor ya tiene en caché. Mide sobre todo la
  distancia de red hasta el servidor.
- **No cacheada**: subdominios aleatorios de zonas populares. El servidor tiene que
  preguntar al autoritativo de la zona, así que mide su capacidad real de resolución.
- **.com**: nombres aleatorios inexistentes bajo .com. El servidor tiene que preguntar a
  los servidores de .com, así que mide lo bien conectado que está con ellos.

Además se mide la **calidad CDN**: a qué distancia (tiempo de ida y vuelta TCP) quedan los
servidores web que el DNS asigna para sitios servidos por CDN. Un DNS muy rápido que manda
al usuario a un nodo CDN lejano empeora la carga de todas las páginas.

Y se comprueba si el servidor **secuestra NXDOMAIN**: si devuelve una IP (normalmente de
una página de publicidad) para nombres que no existen.

No depende de la interfaz gráfica; informa del avance mediante callbacks.
"""
from __future__ import annotations

import ipaddress
import random
import re
import socket
import statistics
import string
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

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
# Tienen que ser zonas sin DNSSEC y sin comodín: con DNSSEC, los resolvers con caché
# NSEC agresiva (RFC 8198) podrían responder el NXDOMAIN desde la caché, y con un
# comodín el nombre aleatorio existiría. Comprobado en diciembre de 2026.
UNCACHED_ZONES = [
    "google.com",
    "amazon.com",
    "facebook.com",
    "yahoo.com",
    "microsoft.com",
    "wikipedia.org",
]

# Sitios servidos por CDN que eligen el nodo según el DNS que pregunta. En cada ronda se
# resuelve uno (por turno) con cada servidor y al final se mide el tiempo de conexión a
# todas las IPs recibidas. Hacen falta varias muestras por sitio: los CDN reparten la
# carga devolviendo IPs distintas en cada consulta (Google alterna entre nodos a 10 y a
# 20 ms sin que importe el DNS), y con una sola muestra el resultado sería cuestión de suerte.
CDN_HOSTS = [
    "www.google.com",
    "www.youtube.com",
    "www.facebook.com",
    "www.microsoft.com",
    "www.apple.com",
    "www.amazon.com",
]
CDN_PORT = 443
CDN_CONNECT_TIMEOUT = 1.5
CDN_ATTEMPTS = 3

# Un servidor que no responde a este número de consultas iniciales seguidas se
# marca como inaccesible y se excluye del resto de la prueba.
DEAD_AFTER_FAILURES = 3

# --- Recomendación ---
#
# La puntuación estima cuántos milisegundos de espera le cuesta al usuario cada
# servidor (menos es mejor). Para cada tipo de consulta:
#
#     coste = (mediana + p90) / 2 + tasa_de_pérdidas × LOSS_PENALTY_MS
#
# - La mediana es la latencia típica y no se deja arrastrar por un pico aislado de la
#   red local, a diferencia de la media.
# - El p90 recoge la cola: un servidor que a menudo tarda mucho se nota al navegar.
# - Una consulta perdida no cuesta «el tiempo de espera de la prueba», sino lo que tarda
#   el sistema en reintentar: el cliente DNS de Windows reenvía la consulta tras 1 s.
#
# Los tres costes se combinan con pesos que reflejan con qué frecuencia ocurre cada
# caso al navegar (la mayoría de las consultas se responden desde la caché) y se suma
# el tiempo de conexión a los CDN.

# Servidores con menos fiabilidad que esta quedan descartados del top.
MIN_RELIABILITY = 95.0
LOSS_PENALTY_MS = 1000.0
WEIGHTS = {"cached": 0.6, "uncached": 0.25, "dotcom": 0.15}
# Cada ms de más hasta el nodo CDN pesa como un ms de DNS. Es conservador: en una
# conexión HTTPS se paga varias veces (TCP, TLS, petición), pero no todos los sitios
# eligen el nodo por DNS.
CDN_WEIGHT = 1.0
# Respuestas falsas a nombres inexistentes a partir de las cuales se considera que el
# servidor secuestra NXDOMAIN (más de una, para no confundirlo con un caso aislado).
HIJACK_THRESHOLD = 2
# Puntuaciones que difieren menos que esto (en proporción) son un empate técnico: medir
# dos veces el mismo servidor da diferencias de ese orden.
TIE_MARGIN = 0.05

CATEGORIES = ("cached", "uncached", "dotcom")

# --- Clasificación previa ---
#
# Si se piden pre-consultas, todos los servidores hacen primero esas rondas. Después se
# hace un corte: solo siguen los FINALISTS mejores (con la puntuación completa, CDN
# incluido) más los empatados con el último y los servidores protegidos (el DNS del
# sistema, que es la referencia). Los demás quedan descartados con sus datos de la
# clasificación, y los finalistas empiezan de cero la final con el número de consultas
# pedido, para que sus resultados correspondan exactamente a esas rondas.
FINALISTS = 10
# Con menos pre-consultas no da tiempo a resolver todos los sitios de CDN_HOSTS y la
# medición CDN del corte sale incompleta.
RECOMMENDED_PRE_QUERIES = len(CDN_HOSTS)


class Phase:
    """Fases de rondas de la prueba, para informar de por cuál va."""
    PRE = "pre"
    FINAL = "final"


class Status:
    PENDING = "Pendiente"
    TESTING = "Probando"
    CDN = "Midiendo CDN"
    DONE = "Completado"
    DEAD = "Sin respuesta"
    CANCELLED = "Cancelado"
    ELIMINATED = "Descartado"


def parse_address(text: str) -> str | None:
    """Devuelve la IP normalizada (v4 o v6) o None si el texto no es una IP válida."""
    try:
        return str(ipaddress.ip_address(text.strip().strip("[]")))
    except ValueError:
        return None


@dataclass
class Reply:
    ms: float
    rcode: int
    addresses: list[str]

    @property
    def is_answer(self) -> bool:
        """Respuesta válida a un dominio que existe: NOERROR con al menos una IP."""
        return self.rcode == dns.rcode.NOERROR and bool(self.addresses)

    @property
    def is_negative(self) -> bool:
        """Respuesta correcta a un nombre inexistente."""
        return self.rcode == dns.rcode.NXDOMAIN or (
            self.rcode == dns.rcode.NOERROR and not self.addresses
        )


def send_query(address: str, qname: str, timeout: float) -> Reply | None:
    """Consulta el registro A de qname. Devuelve None si no hay respuesta a tiempo."""
    query = dns.message.make_query(qname, dns.rdatatype.A)
    start = time.perf_counter()
    try:
        response = dns.query.udp(query, address, timeout=timeout)
    except (dns.exception.DNSException, OSError, ValueError):
        return None
    elapsed_ms = (time.perf_counter() - start) * 1000
    addresses = [
        rdata.address
        for rrset in response.answer
        if rrset.rdtype == dns.rdatatype.A
        for rdata in rrset
    ]
    return Reply(elapsed_ms, response.rcode(), addresses)


def timed_query(address: str, qname: str, timeout: float) -> float | None:
    """Tiempo en ms de una consulta respondida con NOERROR o NXDOMAIN, o None."""
    reply = send_query(address, qname, timeout)
    if reply is None or reply.rcode not in (dns.rcode.NOERROR, dns.rcode.NXDOMAIN):
        return None
    return reply.ms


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


def tcp_rtt(ip: str, port: int = CDN_PORT, timeout: float = CDN_CONNECT_TIMEOUT,
            attempts: int = CDN_ATTEMPTS) -> float | None:
    """Tiempo mínimo de establecimiento de conexión TCP en ms (≈ un viaje de ida y vuelta)."""
    best = None
    for _ in range(attempts):
        start = time.perf_counter()
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                elapsed = (time.perf_counter() - start) * 1000
        except OSError:
            continue
        best = elapsed if best is None else min(best, elapsed)
    return best


def random_label(length: int = 16) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=length))


def percentile(values: list[float], pct: float) -> float | None:
    """Percentil con interpolación lineal entre muestras ordenadas."""
    if not values:
        return None
    s = sorted(values)
    pos = (len(s) - 1) * pct / 100
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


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
            "median": statistics.median(s) if s else None,
            "p90": percentile(s, 90),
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
    dotcom: TimingStats = field(default_factory=TimingStats)
    # Respuestas con IP a nombres que no existen.
    hijacked: int = 0
    # IPs que ha devuelto el servidor para cada sitio de CDN_HOSTS.
    cdn_ips: dict[str, list[str]] = field(default_factory=dict)
    # Tiempo medio de conexión a los nodos CDN que asigna el servidor.
    cdn_ms: float | None = None

    def summary(self) -> dict:
        """Copia inmutable de los resultados, segura para pasar a otro hilo."""
        stats = [getattr(self, key) for key in CATEGORIES]
        sent = sum(t.sent for t in stats)
        received = sum(len(t.samples) for t in stats)
        return {
            "name": self.name,
            "address": self.address,
            "status": self.status,
            **{key: getattr(self, key).summary() for key in CATEGORIES},
            "reliability": received / sent * 100 if sent else None,
            "hijacked": self.hijacked,
            "cdn_ms": self.cdn_ms,
        }


# --- Puntuación y recomendación ---


def category_cost(stats: dict) -> float | None:
    """Coste estimado en ms de un tipo de consulta (ver comentario de LOSS_PENALTY_MS)."""
    if stats["median"] is None or not stats["sent"]:
        return None
    loss_rate = 1 - stats["received"] / stats["sent"]
    return (stats["median"] + stats["p90"]) / 2 + loss_rate * LOSS_PENALTY_MS


def dns_cost(summary: dict) -> float | None:
    """Coste DNS ponderado del servidor, en ms. None si falta algún tipo de consulta."""
    costs = {key: category_cost(summary[key]) for key in CATEGORIES}
    if any(c is None for c in costs.values()):
        return None
    return sum(WEIGHTS[key] * costs[key] for key in CATEGORIES)


def is_hijacking(summary: dict) -> bool:
    return summary.get("hijacked", 0) >= HIJACK_THRESHOLD


def exclusion_reason(summary: dict) -> str | None:
    """Motivo por el que un servidor no puede entrar en el top, o None si puede."""
    if summary["status"] == Status.DEAD:
        return "No responde"
    if summary["status"] == Status.ELIMINATED:
        return "Descartado en la clasificación (datos de las pre-consultas)"
    if is_hijacking(summary):
        return "Secuestra NXDOMAIN (devuelve IPs para dominios que no existen)"
    if dns_cost(summary) is None:
        return "Sin datos suficientes"
    if (summary["reliability"] or 0) < MIN_RELIABILITY:
        return f"Fiabilidad inferior al {MIN_RELIABILITY:.0f} %"
    return None


def score_servers(summaries: list[dict]) -> list[float | None]:
    """Puntuación de cada servidor en ms estimados (menos es mejor); None si se excluye.

    Si a un servidor le falta la medición CDN (p. ej. se bloquean las conexiones), se le
    asigna el peor valor medido, para no premiarle por no tener el dato.
    """
    eligible = [i for i, s in enumerate(summaries) if exclusion_reason(s) is None]
    cdn_values = [summaries[i]["cdn_ms"] for i in eligible if summaries[i]["cdn_ms"] is not None]
    worst_cdn = max(cdn_values) if cdn_values else 0.0

    scores: list[float | None] = [None] * len(summaries)
    for i in eligible:
        cdn = summaries[i]["cdn_ms"]
        scores[i] = dns_cost(summaries[i]) + CDN_WEIGHT * (cdn if cdn is not None else worst_cdn)
    return scores


def is_tie(score_a: float, score_b: float) -> bool:
    """Si la diferencia entre dos puntuaciones está dentro del margen de error."""
    return abs(score_a - score_b) <= TIE_MARGIN * min(score_a, score_b)


def provider_key(summary: dict) -> str:
    """Clave que agrupa las IPs de un mismo servicio DNS (primaria y secundaria).

    Se agrupa por nombre: «DNS4EU Ad-block» 86.54.11.13 y 86.54.11.213 son el mismo
    servicio. El sufijo «(sistema)» no cuenta, para que el DNS del sistema se agrupe con
    la otra IP del mismo servicio. Un servidor sin nombre (nombre = IP) va solo.
    """
    name = summary["name"].strip()
    if not name or name == summary["address"]:
        return summary["address"]
    return re.sub(r"\s*\(sistema\)$", "", name, flags=re.IGNORECASE).casefold()


def provider_groups(summaries: list[dict], scores: list[float | None]) -> list[list[int]]:
    """Grupos de IPs del mismo servicio con puntuación, del mejor grupo al peor.

    Dentro de cada grupo, las IPs van de la mejor a la peor.
    """
    ranked = sorted((i for i, sc in enumerate(scores) if sc is not None), key=lambda i: scores[i])
    groups: dict[str, list[int]] = {}
    for i in ranked:
        groups.setdefault(provider_key(summaries[i]), []).append(i)
    return list(groups.values())


def recommend(summaries: list[dict], count: int = 3) -> list[int]:
    """Índices de los servidores más recomendados, del mejor al peor.

    Como mucho una IP por servicio: dos IPs del mismo servicio (primaria y secundaria)
    suelen dar casi lo mismo y ocuparían dos puestos del podio sin aportar una opción nueva.
    """
    return [group[0] for group in provider_groups(summaries, score_servers(summaries))[:count]]


def select_finalists(summaries: list[dict], candidates: Iterable[int],
                     protected: Iterable[int] = (), count: int = FINALISTS) -> list[int]:
    """Índices de los servidores que pasan el corte, del mejor al peor.

    Pasan los `count` mejores por puntuación, los empatados con el último de ellos y los
    protegidos que estén entre los candidatos. Los excluidos del top (fiabilidad baja,
    secuestro de NXDOMAIN) no pasan salvo que estén protegidos.
    """
    candidates = list(candidates)
    scores = score_servers(summaries)
    ranked = sorted((i for i in candidates if scores[i] is not None), key=lambda i: scores[i])
    finalists = ranked[:count]
    if len(ranked) > count:
        last = scores[finalists[-1]]
        finalists += [i for i in ranked[count:] if is_tie(scores[i], last)]
    finalists += [i for i in protected if i in candidates and i not in finalists]
    return finalists


class Benchmark:
    """Ejecuta la prueba de forma secuencial.

    Las rondas se intercalan entre servidores (en orden aleatorio en cada ronda)
    para que una congestión puntual de la red no penalice solo a uno de ellos.

    Con `pre_queries` > 0 y más de FINALISTS servidores vivos se hace antes una
    clasificación (ver FINALISTS); `protected` son los índices de los servidores que
    pasan siempre el corte.
    """

    def __init__(
        self,
        servers: list[tuple[str, str]],
        queries: int = 30,
        timeout: float = 2.0,
        pre_queries: int = 0,
        on_update: Callable[[int, ServerResult], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        on_message: Callable[[str], None] | None = None,
        on_phase: Callable[[str, int, int, int, int], None] | None = None,
        protected: Iterable[int] = (),
    ):
        self.results = [ServerResult(name, address) for name, address in servers]
        self.queries = queries
        self.pre_queries = pre_queries
        self.timeout = timeout
        self.protected = set(protected)
        self._on_update = on_update or (lambda i, r: None)
        self._on_progress = on_progress or (lambda done, total: None)
        self._on_message = on_message or (lambda text: None)
        # on_phase(fase, ronda en curso (desde 1), rondas, servidores hechos en la ronda,
        # servidores por ronda). Con rondas = 0 la fase no se hace.
        self._on_phase = on_phase or (lambda phase, current, rounds, done, total: None)
        self._stopped = False
        self._done = 0
        # Estimación inicial por servidor: un paso de preparación, uno por ronda y uno de
        # medición CDN. Se recalcula al saber cuántos responden y tras la clasificación.
        self._total = len(self.results) * (pre_queries + queries + 2)
        # El tiempo de conexión a una IP no depende del DNS que la devolvió.
        self._rtt_cache: dict[str, float | None] = {}

    def stop(self) -> None:
        self._stopped = True

    def run(self) -> list[ServerResult]:
        alive = self._prepare_servers()
        if self.pre_queries > 0 and len(alive) > FINALISTS and not self._stopped:
            # Estimación (no se sabe cuántos pasarán): rondas de clasificación y CDN de
            # todos, y después rondas y CDN de los finalistas.
            self._set_remaining(len(alive) * (self.pre_queries + 1)
                                + FINALISTS * (self.queries + 1))
            self._on_message(f"Clasificación: {len(alive)} servidores, "
                             f"{self.pre_queries} pre-consultas; pasan los {FINALISTS} mejores")
            self._run_rounds(alive, self.pre_queries, Phase.PRE)
            alive = self._cut(alive)
        else:
            self._on_phase(Phase.PRE, 0, 0, 0, 0)
            self._set_remaining(len(alive) * (self.queries + 1))

        self._run_rounds(alive, self.queries, Phase.FINAL)
        self._measure_cdn(alive)

        for i, result in enumerate(self.results):
            if result.status not in (Status.DEAD, Status.DONE, Status.ELIMINATED):
                result.status = Status.CANCELLED if self._stopped else Status.DONE
                self._on_update(i, result)
        return self.results

    def _run_rounds(self, alive: list[int], rounds: int, phase: str) -> None:
        for round_no in range(rounds):
            if self._stopped:
                break
            random.shuffle(alive)
            self._on_phase(phase, round_no + 1, rounds, 0, len(alive))
            for done, i in enumerate(alive, start=1):
                if self._stopped:
                    break
                self._run_round(self.results[i], round_no)
                self._on_update(i, self.results[i])
                self._on_phase(phase, round_no + 1, rounds, done, len(alive))
                self._step()

    def _run_round(self, result: ServerResult, round_no: int) -> None:
        # Todos los servidores reciben la misma mezcla de dominios y zonas en cada
        # ronda, para que la comparación sea justa.
        cached_name = CACHED_DOMAINS[round_no % len(CACHED_DOMAINS)]
        zone = UNCACHED_ZONES[round_no % len(UNCACHED_ZONES)]
        reply = send_query(result.address, cached_name, self.timeout)
        # Un error (SERVFAIL, REFUSED) o una respuesta sin IP cuenta como fallo.
        result.cached.add(reply.ms if reply and reply.is_answer else None)

        for stats, qname in (
            (result.uncached, f"{random_label()}.{zone}"),
            (result.dotcom, f"{random_label()}.com"),
        ):
            reply = send_query(result.address, qname, self.timeout)
            if reply is None:
                stats.add(None)
            elif reply.is_negative:
                stats.add(reply.ms)
            elif reply.rcode == dns.rcode.NOERROR:
                # Ha devuelto una IP para un nombre que no existe.
                result.hijacked += 1
                stats.add(reply.ms)
            else:
                stats.add(None)

        # Muestra CDN: qué IPs asigna el servidor (las conexiones se miden al final,
        # para no interferir con los tiempos de las consultas).
        host = CDN_HOSTS[round_no % len(CDN_HOSTS)]
        reply = send_query(result.address, host, self.timeout)
        if reply is not None and reply.is_answer:
            ips = [a for a in reply.addresses if ipaddress.ip_address(a).is_global]
            result.cdn_ips.setdefault(host, []).extend(ips)

    def _cut(self, alive: list[int]) -> list[int]:
        """Fin de la clasificación: mide el CDN, deja los finalistas y los pone a cero.

        Las IPs medidas quedan en la caché, así que en la medición final solo se miden
        las que aparezcan después.
        """
        if self._stopped:
            return alive
        self._on_message("Clasificación: midiendo CDN…")
        self._measure_cdn(alive, final=False)
        if self._stopped:
            return alive
        summaries = [r.summary() for r in self.results]
        finalists = select_finalists(summaries, alive, self.protected)
        for i in alive:
            result = self.results[i]
            if i in finalists:
                # La final empieza de cero: sus resultados son solo los de la final.
                result = self.results[i] = ServerResult(result.name, result.address)
                result.status = Status.TESTING
            else:
                result.status = Status.ELIMINATED
            self._on_update(i, result)
        self._set_remaining(len(finalists) * (self.queries + 1))
        self._on_message(f"Final: {len(finalists)} servidores, {self.queries} consultas "
                         f"({len(alive) - len(finalists)} descartados en la clasificación)")
        return finalists

    def _measure_cdn(self, alive: list[int], final: bool = True) -> None:
        """Mide a qué distancia quedan los nodos CDN que ha asignado cada servidor.

        Media por sitio de todas las IPs recibidas, y después media entre sitios, para
        que cada sitio pese lo mismo aunque devuelva más IPs.
        """
        for i in alive:
            if self._stopped:
                break
            result = self.results[i]
            result.status = Status.CDN
            self._on_update(i, result)
            host_means = []
            for ips in result.cdn_ips.values():
                if self._stopped:
                    break
                rtts = []
                for ip in ips:
                    if ip not in self._rtt_cache:
                        self._rtt_cache[ip] = tcp_rtt(ip)
                    if self._rtt_cache[ip] is not None:
                        rtts.append(self._rtt_cache[ip])
                if rtts:
                    host_means.append(statistics.fmean(rtts))
            # Con menos de la mitad de los sitios medidos la media no es comparable.
            if not self._stopped:
                enough = len(host_means) * 2 >= len(CDN_HOSTS)
                result.cdn_ms = statistics.fmean(host_means) if enough else None
                result.status = Status.DONE if final else Status.TESTING
            self._on_update(i, result)
            self._step()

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
                self._step(self.queries + 1)  # no participará en las rondas ni en el CDN
            self._step()
        return alive

    def _prime_cache(self, address: str) -> bool:
        answered = False
        for n, domain in enumerate(CACHED_DOMAINS):
            if self._stopped:
                break
            reply = send_query(address, domain, self.timeout)
            if reply is not None and reply.is_answer:
                answered = True
            elif not answered and n + 1 >= DEAD_AFTER_FAILURES:
                return False
        return answered

    def _set_remaining(self, steps: int) -> None:
        """Ajusta el total de pasos del progreso a los que quedan desde ahora."""
        self._total = self._done + steps
        self._on_progress(self._done, self._total)

    def _step(self, count: int = 1) -> None:
        self._done += count
        self._on_progress(self._done, self._total)
