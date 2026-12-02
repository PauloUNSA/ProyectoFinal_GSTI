# Delimitador de cauces

Marca automáticamente las quebradas y torrenteras sobre una imagen satelital, en las zonas que
no tienen hitos ANA. Devuelve la **margen derecha** y la **margen izquierda** en el mismo
formato que usa el visor para los límites ANA. Con esas dos líneas el visor dibuja la franja
roja y la amarilla.

> **Herramienta adicional e independiente.** El visor todavía no la usa: no se importa desde
> `backend/` ni `web/`, y tiene sus propias dependencias. Sus resultados se pueden cargar en
> el visor más adelante si se decide integrarla.

```
delimitador_cauces/
├── delimitar.bat        ← arrastra aquí una imagen .tif (o una carpeta)
├── delimitar.py         ← lo mismo desde la terminal, con opciones
├── modelo/modelo_cauce.npz       clasificador ya entrenado (no hace falta entrenar)
├── red/cauces_arequipa.geojson   cauces del DEM de 30 m de Arequipa (punto de partida)
├── motor/               código (lectura, afinado, exportación)
├── pruebas/             prueba automática con una imagen sintética
├── ejemplos/            vistas de resultado en 9 zonas de Arequipa (JPG)
└── resultados/          se crea al usarlo: una carpeta por imagen (no se sube a git)
```

## Uso

**Lo más simple (Windows):** arrastra un GeoTIFF, o una carpeta con varios, sobre
`delimitar.bat`. Los resultados quedan en `resultados/<nombre de la imagen>/`.

**Desde la terminal:**

Desde la carpeta `delimitador_cauces`:

```powershell
.venv\Scripts\python.exe delimitar.py ..\data\imagery\chullo\chullo_rgb.tif
```

```powershell
.venv\Scripts\python.exe delimitar.py ..\data\imagery
```

Cada imagen tarda de 2 a 7 s.

### ¿Fuera de Arequipa?

La red de cauces incluida solo cubre Arequipa (Cayma, Yanahuara, Cerro Colorado, faldas del
Chachani, Sachaca, Socabaya…). En otra zona hay que indicar por dónde buscar el cauce:

| Opción | Cuándo usarla |
|---|---|
| `--dem dem.tif` | Tienes un DEM (p. ej. Copernicus GLO-30) que cubre la cuenca. Calcula los cauces solo (la primera vez; queda guardado en `red/cache/`). |
| `--cauces linea.geojson` | Dibujas a mano una línea aproximada del cauce, **de aguas arriba hacia aguas abajo**. Basta una línea burda: el sistema busca el cauce real hasta 70 m a cada lado. |

### Opciones

| Opción | Por defecto | Qué hace |
|---|---|---|
| `--salida CARPETA` | `resultados/` | dónde escribir |
| `--umbral` | 0.4 | probabilidad mínima para que un píxel cuente como cauce; súbela si la zona sale muy ancha |
| `--visible-min` | 0.6 | parte del recorrido que la foto debe confirmar para delimitar |
| `--radio` | 70 | cuánto (m) puede apartarse el cauce de la línea de partida |
| `--modelo` | `modelo/modelo_cauce.npz` | usar otro modelo entrenado |
| `--sin-vista` | — | no generar `vista.png` |

## Qué imagen sirve

- GeoTIFF **RGB georreferenciado**: las imágenes Esri del visor (EPSG:32719, 0,5 m) o
  cualquier otro sistema de coordenadas (si viene en grados se reproyecta a UTM).
- Píxel de 0,3 a 1 m. Con más de 2 m el programa avisa, porque el cauce ya no se distingue bien.
- Una captura de pantalla sin coordenadas **no** sirve.

## Resultados (`resultados/<imagen>/`)

| Archivo | Contenido |
|---|---|
| `vista.png` | foto original al lado de la foto con la delimitación |
| `limites_visor/cNN_tramoK.geojson` | **para el visor**: una línea `Derecha` y una `Izquierda` (propiedad `bank`) por tramo, en EPSG:4326, como `limites-faja-cayma.geojson` |
| `cauce.geojson` | polígono del cauce por tramo, con su ancho medio |
| `bordes.geojson` | todas las márgenes juntas (`bank` = Izquierda/Derecha) |
| `eje.geojson` | eje del cauce: `confirmado_por_la_foto` o `sin_confirmar` (la línea punteada) |
| `resumen.json` | corrientes, longitudes, % confirmado, ancho por tramo |

Derecha e izquierda se cuentan **mirando aguas abajo**, igual que en la ANA.

## Ejemplos

Vistas generadas con esta herramienta (foto original a la izquierda, delimitación a la derecha):

![Cayma este](ejemplos/cayma_este.jpg)

| Zona | Tramos delimitados | Cauce (ha) | Eje confirmado por la foto |
|---|---|---|---|
| [Chullo](ejemplos/chullo.jpg) | 17 | 24,6 | 80 % |
| [Cayma este](ejemplos/cayma_este.jpg) | 4 | 5,2 | 94 % |
| [Alto Selva Alegre](ejemplos/alto_selva_alegre.jpg) | 1 | 5,1 | 75 % |
| [Sachaca](ejemplos/sachaca.jpg) | 7 | 3,4 | 39 % |
| [Socabaya](ejemplos/socabaya.jpg) | 8 | 3,0 | 54 % |
| [Cerro Colorado (Libertad)](ejemplos/cerro_colorado_libertad.jpg) | 5 | 3,0 | 66 % |
| [J. L. Bustamante y Rivero sur](ejemplos/jlbyr_sur.jpg) | 2 | 0,4 | 32 % |
| [Hunter](ejemplos/hunter.jpg) | 0 | 0 | 0 % |
| [Miraflores](ejemplos/miraflores_aqp.jpg) | 0 | 0 | 0 % |

En Hunter y Miraflores la foto no confirma ningún tramo (en zona urbana el cauce suele estar
canalizado o cubierto), así que solo queda la línea punteada. De estas zonas, solo la imagen
de Chullo está en el repositorio (`data/imagery/chullo/`); las demás no se subieron.

## Cómo funciona

1. Un clasificador pequeño calcula, píxel a píxel, la probabilidad de que la foto muestre un
   cauce. Mira color, textura y formas alargadas a varias escalas, y se entrenó con la faja
   ANA de Chullo y con cauces de OpenStreetMap.
2. Parte de la línea del cauce del DEM de 30 m (o de la tuya) y busca, dentro de ±70 m, el
   recorrido más probable del cauce en la foto.
3. Desde ese eje mide hasta dónde sigue el cauce a cada lado. Así salen las dos márgenes como
   líneas suaves, sin rizos ni escalones.
4. Si la foto confirma menos del 60 % de un recorrido (cauce tapado, canalizado o inexistente),
   no se delimita y solo queda la línea punteada.

## Límites (léelos antes de usar los resultados)

- **No es una delimitación legal** de faja marginal: es una guía para las zonas sin hitos.
- En Chullo, con tramos que el modelo no vio al entrenar, el eje quedó a 3,5–7 m de la línea
  ANA, y la coincidencia con la faja fue de 0,33–0,47 (IoU). El cauce que ve la foto (lecho y
  vegetación) suele ser más ancho que la faja ANA de ~18 m. Si necesitas que sea más angosto,
  sube `--umbral`.
- En zona urbana a veces confunde calles con cauce y deja tramos sueltos. Revisa siempre
  `vista.png`.
- El modelo se entrenó en el estudio Quebradas_GSTI (`scripts/06_delimitacion_fina.py`). Para
  usar un modelo reentrenado, reemplaza `modelo/modelo_cauce.npz` o pásalo con `--modelo`.

## Instalación

Necesita Python 3.10 o superior. Una sola vez, dentro de la carpeta `delimitador_cauces`:

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`delimitar.bat` busca primero `.venv` dentro de esta carpeta, luego `..\.venv-ml` (el del
visor, al que le falta `scipy`) y, por último, el `python` del sistema. Si falta una librería,
el programa lo dice y muestra el comando para instalarla.

## Prueba

```powershell
.venv\Scripts\python.exe -m unittest discover -s pruebas
```
