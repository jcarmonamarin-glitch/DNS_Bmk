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

El podio tiene como mucho una IP por servicio: las dos IPs de un mismo servicio (primaria y
secundaria, p. ej. 86.54.11.13 y 86.54.11.213 de DNS4EU) suelen dar casi lo mismo, así que la
tarjeta muestra la mejor y, al lado, la otra para usarla como DNS secundario. Se agrupan por
nombre en la lista.

### Clasificación

Con muchos servidores, la prueba tiene dos fases: todos hacen las **pre-consultas** y solo los
10 mejores (más los empatados con el décimo y el DNS del sistema) pasan a la **final**, donde
empiezan de cero con el número de **consultas** indicado. Con 0 pre-consultas no hay
clasificación.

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
- Importar servidores de la lista de [proveedores DNS conocidos de AdGuard](https://adguard-dns.io/kb/general/dns-providers/)
  (IPv4), comprobando antes cuáles responden.
- Clasificación previa para descartar los lentos y centrar la prueba en los 10 mejores.
- Progreso por fases (clasificación y final), con una marca por ronda y tiempo restante.
- Gráfica de barras comparativa y tabla ordenable con puntuación, mediana, p90, CDN,
  fiabilidad y observaciones (pasa el ratón por las cabeceras o por las filas para ver detalles).
- Podio con los 3 servicios recomendados (oro, plata y bronce) y su comparación con el DNS
  que usas ahora.
- Tema claro y oscuro que sigue al del sistema.
- La lista, las opciones y el tamaño de la ventana se guardan entre sesiones.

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

### Ejecutable para Windows

```bash
pip install pyinstaller
python build_exe.py
```

Genera `dist/DNS Benchmark.exe`, un único fichero que no necesita Python instalado.

## Estructura

- `dnsbench/engine.py`: motor de pruebas (sin dependencias de la interfaz).
- `dnsbench/servers.py`: lista predefinida y lectura de listas de servidores.
- `dnsbench/sources.py`: descarga de la lista de proveedores de AdGuard.
- `dnsbench/gui.py`: ventana principal, lista de servidores e importación.
- `dnsbench/widgets.py`: progreso, podio y gráfica (dibujados a mano).
- `dnsbench/theme.py`: tema claro/oscuro, hoja de estilo e iconos.
- `main.py`: punto de entrada; `build_exe.py`: empaquetado con PyInstaller.

## Contribuir

Se aceptan *issues* y *pull requests*.
