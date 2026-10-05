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
  - `timed_query()`: consulta A por UDP, devuelve ms o `None` (NOERROR y NXDOMAIN cuentan como respuesta).
  - `check_server()`: comprobación rápida de si un servidor responde (consulta DNS, **no** ping ICMP:
    muchos DNS no responden a ICMP y responder a ICMP no prueba que resuelvan).
  - `Benchmark`: precarga la caché con `CACHED_DOMAINS`; marca como muerto un servidor que falla
    las 3 primeras consultas; después hace N rondas intercaladas entre servidores en orden aleatorio
    (secuencial a propósito, para que las mediciones no se interfieran). Cacheado = dominios populares;
    no cacheado = subdominio aleatorio de `UNCACHED_ZONES`.
  - `recommend()`: top 3. Descarta fiabilidad < `MIN_RELIABILITY` (95 %), puntúa
    `CACHED_WEIGHT` (0,6) × cacheado/mejor + 0,4 × no cacheado/mejor.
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
- `dnsbench/gui.py`:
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
- `w.grab().save("x.png")` para capturas. Guardar y restaurar `QSettings` en los tests.

## Historial de decisiones

- Elegido PySide6 frente a CustomTkinter/Tkinter.
- Primera versión: cacheado + no cacheado, gráfica de barras, lista predefinida de DNS públicos.
  Importar/exportar listas y CSV se descartó por ahora.
- Fuentes como public-dns.info descartadas: son routers domésticos abiertos por error.

## Pendiente / ideas

- Falta licencia (repo público: sin licencia nadie puede reutilizar el código). Se sugirió MIT.
- Posible ajuste en la GUI para el peso cacheado ↔ no cacheado y la fiabilidad mínima.
- Exportar resultados (CSV), empaquetar como .exe (PyInstaller), test "dotcom" como GRC,
  detección de servidores que secuestran NXDOMAIN, soporte DoH/DoT.
- No hay tests automatizados todavía.
