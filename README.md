# DNS Benchmark

Aplicación de escritorio (Python + PySide6) para comparar la velocidad de servidores DNS,
inspirada en *DNS Benchmark* de GRC.

## Qué mide

Para cada servidor de la lista, en cada ronda:

- **Cacheado**: dominios populares que el servidor ya tiene en caché (se precargan antes de
  medir). Indica sobre todo la latencia de red hasta el servidor. Solo cuenta como respuesta
  un NOERROR con al menos una IP.
- **No cacheado**: subdominios aleatorios inexistentes (p. ej. `x7k2m9q4ab1cd3ef.google.com`),
  que obligan al servidor a consultar al autoritativo. Las zonas usadas no tienen DNSSEC ni
  comodín, para que el servidor no pueda responder desde la caché.
- **.com**: nombres `.com` aleatorios inexistentes, que obligan al servidor a consultar a los
  servidores de `.com` (como el test *dotcom* de GRC).
- **Fiabilidad**: porcentaje de consultas respondidas correctamente (las que superan el tiempo
  de espera o devuelven SERVFAIL/REFUSED cuentan como perdidas).

Además:

- **CDN**: en cada ronda se resuelve, por turno, uno de varios sitios servidos por CDN
  (Google, YouTube, Facebook, Microsoft, Apple, Amazon) y al final se mide el tiempo de
  conexión TCP a todas las IPs recibidas. Un DNS rápido que te manda a un nodo CDN lejano
  hace que las webs carguen más lento. Hacen falta varias muestras por sitio porque los CDN
  reparten carga devolviendo IPs distintas en cada consulta, sin que importe el DNS.
- **Secuestro de NXDOMAIN**: si un servidor devuelve IPs para nombres que no existen
  (normalmente para mostrar publicidad), se marca y no se recomienda.

De cada tipo de consulta se muestran la **mediana** (latencia típica, sin que un pico aislado
de la red la deforme) y el **p90** (el 90 % de las consultas tardó eso o menos: indica cómo de
constante es). Todos los servidores reciben los mismos dominios en cada ronda, en orden
aleatorio entre servidores para que una congestión puntual de la red no perjudique a uno solo.
Los servidores que no responden a las primeras consultas se marcan como «Sin respuesta».

## Cómo se elige el top 3

La puntuación estima los milisegundos que cuesta cada servidor al navegar (menos es mejor):

1. Por tipo de consulta: `(mediana + p90) / 2 + pérdidas × 1000 ms`. Una consulta perdida
   cuesta lo que tarda Windows en reintentar (1 s), así que un 1 % de pérdidas suma 10 ms.
2. Se ponderan: 60 % cacheado, 25 % no cacheado, 15 % `.com`.
3. Se suma el tiempo medio de conexión a los CDN que asigna.

No se recomiendan los servidores que pierden más del 5 % de las consultas ni los que
secuestran NXDOMAIN. Si el 1º y el 2º difieren menos de un 5 %, se avisa de que están
empatados: medir dos veces el mismo servidor da diferencias de ese orden. El motivo por el que
un servidor queda fuera aparece en la columna «Observaciones».

Metodología basada en [GRC DNS Benchmark](https://www.grc.com/dns/benchmark.htm) (cacheado,
no cacheado, .com, detección de secuestro de NXDOMAIN), el uso de percentiles para la latencia
de cola de [ISC](https://www.isc.org/blogs/bind-resolver-performance-november-2023) y estudios
sobre cómo el DNS elegido afecta al nodo CDN asignado
([arXiv 2502.05763](https://arxiv.org/abs/2502.05763)).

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
- Gráfica de barras comparativa y tabla ordenable con puntuación, mediana, p90, CDN,
  fiabilidad y observaciones (pasa el ratón por las cabeceras para ver qué significa cada una).
- Top 3 de servidores recomendados (oro, plata y bronce) al terminar la prueba.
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
