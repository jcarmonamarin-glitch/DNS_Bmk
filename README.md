# DNS Benchmark

Aplicación de escritorio (Python + PySide6) para comparar la velocidad de servidores DNS,
inspirada en *DNS Benchmark* de GRC.

## Qué mide

Para cada servidor de la lista:

- **Cacheado**: tiempo de respuesta para dominios populares que el servidor ya tiene en caché
  (se precargan antes de medir). Indica la latencia de red hasta el servidor.
- **No cacheado**: tiempo de respuesta para subdominios aleatorios inexistentes
  (p. ej. `x7k2m9q4ab1c.google.com`), que obligan al servidor a consultar al autoritativo.
  Indica cómo de rápido resuelve el servidor algo que no conoce.
- **Fiabilidad**: porcentaje de consultas respondidas (las que superan el tiempo de espera o
  devuelven error cuentan como perdidas).

Las rondas se reparten entre servidores en orden aleatorio para que una congestión puntual
de la red no perjudique a uno solo. Los servidores que no responden a las primeras consultas
se marcan como «Sin respuesta» y se excluyen.

## Funciones

- Lista editable de servidores con casillas para elegir cuáles probar.
- Lista predefinida de 50 servidores relevantes para España: DNS públicos (Google, Cloudflare,
  Quad9, DNS4EU, AdGuard, Control D, OpenDNS, CleanBrowsing...) en sus variantes sin filtro,
  antimalware, antipublicidad y control parental, más los de los principales operadores
  españoles (que normalmente solo responden a sus propios clientes).
- Detección de los DNS que está usando el sistema en ese momento.
- Comprobación al arrancar de qué servidores responden, y botón «Borrar muertos» para
  quitarlos antes de la prueba.
- Añadir varios servidores a la vez pegando una IP por línea (IPv4 e IPv6).
- Gráfica de barras comparativa y tabla ordenable con media, mínimo y máximo.
- Top 3 de servidores recomendados (oro, plata y bronce) al terminar la prueba. Se descartan
  los que pierden más del 5 % de las consultas y se puntúa un 60 % la latencia cacheada y un
  40 % la no cacheada, cada una relativa al mejor servidor.
- La lista y las opciones se guardan entre sesiones.

## Instalación y uso

Requiere Python 3.10 o superior.

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
python main.py
```

## Estructura

- `dnsbench/engine.py`: motor de pruebas (sin dependencias de la interfaz).
- `dnsbench/servers.py`: lista predefinida y lectura de listas de servidores.
- `dnsbench/gui.py`: interfaz gráfica.
- `main.py`: punto de entrada.

## Contribuir

Se aceptan *issues* y *pull requests*.
