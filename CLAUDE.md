# DNS Benchmark — contexto del proyecto

Aplicación de escritorio en Python + PySide6 para comparar servidores DNS (latencia
cacheada, no cacheada y fiabilidad), inspirada en *DNS Benchmark* de GRC.
Repositorio: https://github.com/jcarmonamarin-glitch/DNS_Bmk (público, abierto a contribuciones).

## Convenciones

- Interfaz, comentarios, docstrings y mensajes de commit **en español**.
- El usuario se comunica en español.
- `engine.py` no puede depender de Qt: toda la lógica de medición va ahí y la GUI solo la usa.

## Puesta en marcha

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

- Se usa `PySide6-Essentials` (no `PySide6` completo): con el Python de Microsoft Store la
  instalación completa falla por el límite de 260 caracteres en rutas de Windows.
- Dependencias: `PySide6-Essentials`, `dnspython`.

## Estructura

- `dnsbench/engine.py` — motor sin Qt:
  - `send_query()`: consulta A por UDP, devuelve `Reply(ms, rcode, addresses)` o `None`.
    `timed_query()` la envuelve (NOERROR y NXDOMAIN cuentan como respuesta).
  - `check_server()`: comprobación rápida de si un servidor responde (consulta DNS, **no** ping ICMP:
    muchos DNS no responden a ICMP y responder a ICMP no prueba que resuelvan).
  - `Benchmark`: precarga la caché con `CACHED_DOMAINS`; marca como muerto un servidor que falla
    las 3 primeras consultas; después hace N rondas intercaladas entre servidores en orden aleatorio
    (secuencial a propósito, para que las mediciones no se interfieran). Cada ronda: cacheado
    (dominio popular, exige NOERROR con IP), no cacheado (subdominio aleatorio de `UNCACHED_ZONES`)
    y .com (nombre .com aleatorio). Todos los servidores reciben el mismo dominio/zona en cada ronda.
    Cada ronda resuelve también un sitio de `CDN_HOSTS` (por turno) y guarda las IPs; al final mide
    la conexión TCP:443 a todas (mínimo de 3, caché por IP) y hace media por sitio y luego entre
    sitios. Una sola resolución por sitio no sirve: Google alterna IPs a 10 y 20 ms al azar y eso
    decidía el top (pasó: DNS4EU ganaba al DNS del sistema, mejor en todo lo demás). Una IP devuelta para un nombre inexistente suma a `hijacked`.
  - Clasificación previa: con ≥ `MIN_SERVERS_FOR_CUT` vivos, tras el 30 % de las rondas
    (`qualifying_rounds()`, mínimo 6 para cubrir todos los `CDN_HOSTS`) se mide el CDN con las IPs
    recogidas y `select_finalists()` deja los 10 mejores por puntuación completa + empatados con el
    10.º + `protected` (la GUI pasa el DNS del sistema). Los demás quedan `Status.ELIMINATED`
    con datos provisionales y fuera del top. Los finalistas **conservan** sus muestras (no se
    reinicia); la caché de RTT hace que la medición CDN final solo mida IPs nuevas.
  - `UNCACHED_ZONES` deben ser zonas sin DNSSEC (por la caché NSEC agresiva, RFC 8198) y sin comodín.
  - `score_servers()` / `recommend()`: coste por tipo = (mediana + p90)/2 + pérdidas × 1000 ms
    (reintento de Windows); pesos `WEIGHTS` 0,6/0,25/0,15; más `CDN_WEIGHT` × CDN (si falta, el peor).
    Excluye fiabilidad < 95 % y `hijacked` ≥ 2 (`exclusion_reason()`). `is_tie()`: margen del 5 %.
- `dnsbench/servers.py`:
  - `PUBLIC_SERVERS`: 50 servidores relevantes para España (públicos verificados + operadores españoles).
    Los DNS de operadores (Movistar, Orange, Vodafone, MásMóvil, Euskaltel) solo responden a sus
    clientes; desde otras conexiones salen como muertos y es lo esperado. Las IPs de Vodafone
    (212.166.132.96, 212.73.32.3) y MásMóvil (212.230.135.x) salen de un blog y no se han podido verificar.
  - DNS del sistema: en Windows con `GetAdaptersAddresses` vía ctypes (solo adaptadores activos con
    puerta de enlace). **No** usar `dns.resolver` en Windows: lee el registro y devuelve DNS antiguos de
    adaptadores desconectados (pasó con 10.128.118.219). Se descartan IPv6 link-local y fec0::/10.
  - Las entradas del sistema llevan `"system": True` y se regeneran en cada arranque
    (`with_current_system_servers`).
- `dnsbench/sources.py` (sin Qt): descarga la página «Known DNS Providers» de AdGuard
  (Markdown en GitHub, `AdguardTeam/KnowledgeBaseDNS`) y saca las filas `| DNS, IPv4 |`
  con proveedor (`###`), variante (`####`) y sección (Global/Regional/Personal). `filtered` se
  deduce del nombre (heurística; `None` = no se sabe). Elegida porque es la única fuente mantenida
  con IPs UDP/53; DNSCrypt solo trae DoH/DNSCrypt. Sin licencia: se descarga, no se copia al repo.
  De momento solo IPv4.
- `dnsbench/gui.py`:
  - `ImportDialog` («Importar de AdGuard…»): descarga, quita las IPs que ya están en la lista,
    las comprueba (16 hilos) y marca de entrada las que responden en ≤ 80 ms, no filtran y no son
    personales.
  - `ServerList`: lista editable con columna Estado, comprobación automática al arrancar
    (`CheckWorker`, 16 hilos) y botón «Borrar muertos».
  - `BenchmarkWorker` en `QThread`; `BarChart` dibujada a mano con QPainter; tabla ordenable.
  - Top 3 al terminar una prueba completa (no si se detiene): oro/plata/bronce (`RANK_COLORS`).
  - Mientras la prueba está en curso la ordenación de la tabla está desactivada porque la fila i
    corresponde al servidor i.
  - Persistencia con `QSettings("DNSBenchmark", "DNSBenchmark")`: lista de servidores, consultas y timeout.

## Cómo probar sin abrir ventana

```bash
QT_QPA_PLATFORM=offscreen QT_QPA_FONTDIR=C:/Windows/Fonts .venv/Scripts/python -c "..."
```

- Para esperar al final de una prueba, sondear desde el hilo principal con un `QTimer`
  (p. ej. `start_btn.isEnabled()`); no conectar lambdas a señales del worker, porque se
  ejecutan en el hilo del worker y se cuelga.
- `w.grab().save("x.png")` para capturas. Guardar y restaurar `QSettings` en los tests, y hacerlo
  **después** de que `app.exec()` vuelva: en Qt 6 `app.quit()` cierra las ventanas y `closeEvent`
  guarda la lista de la prueba encima de la del usuario (pasó). Más sencillo: anular
  `w.closeEvent = lambda e: e.accept()`.
- No existe `.venv` en este equipo; el Python global (3.12) tiene las dependencias.

## Historial de decisiones

- Elegido PySide6 frente a CustomTkinter/Tkinter.
- Primera versión: cacheado + no cacheado, gráfica de barras, lista predefinida de DNS públicos.
  Importar/exportar listas y CSV se descartó por ahora.
- Fuentes como public-dns.info descartadas: son routers domésticos abiertos por error.

## Pendiente / ideas

- Falta licencia (repo público: sin licencia nadie puede reutilizar el código). Se sugirió MIT.
- Posible ajuste en la GUI para los pesos de la puntuación y la fiabilidad mínima.
- Exportar resultados (CSV), empaquetar como .exe (PyInstaller), soporte DoH/DoT, comprobar
  validación DNSSEC y protección contra *DNS rebinding* (como GRC).
- No hay tests automatizados todavía.
