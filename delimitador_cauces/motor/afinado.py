"""Afinado de la delimitación con la foto satelital.

El DEM de 30 m dice *por dónde* va la quebrada (con ~10 m de error y bordes en escalones
de 30 m). La foto de 0,5 m dice *dónde está* el cauce y hasta dónde llega. El afinado:

1. `rasgos` + `Clasificador`: probabilidad de "cauce" de cada píxel de la foto (1 m), con
   un perceptrón pequeño entrenado sobre color, textura y estructuras lineales a varias
   escalas. Las etiquetas salen de la faja ANA de Chullo y de cauces de OpenStreetMap.
2. `corrientes`: une los enlaces del DEM en corrientes continuas (la principal sigue a la
   de mayor cuenca en cada confluencia).
3. `afinar`: dentro de un corredor de ±70 m alrededor del eje del DEM busca el recorrido
   más probable del cauce en la foto (programación dinámica sobre transectas), y luego mide
   a cada lado hasta dónde sigue el cauce. Así salen el eje, los dos bordes (margen
   izquierda y derecha) y el polígono, con líneas suaves en lugar de celdas de 30 m.
   Donde la foto no muestra un cauce (tapado, canalizado o inexistente) no se dibuja zona.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from rasterio import features
from rasterio.transform import Affine
from scipy import ndimage as ndi
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.ops import unary_union

# --- 1. Probabilidad de cauce en la foto -----------------------------------------------
ESCALAS_PX = (1, 3, 8, 16)       # a 1 m/píxel


def rasgos(rgb: np.ndarray) -> np.ndarray:
    """22 rasgos por píxel: color (luminosidad, verdor, saturación) a 4 escalas, textura,
    bordes y estructuras lineales oscuras o claras de 5–15 m (hessiano)."""
    x = rgb.astype(np.float32) / 255.0
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    suma = r + g + b + 1e-3
    lum = suma / 3
    verde = (2 * g - r - b) / suma
    sat = x.max(-1) - x.min(-1)
    capas = []
    for c in (lum, verde, sat):
        suav = [ndi.gaussian_filter(c, s) for s in ESCALAS_PX]
        capas += suav
        if c is not sat:
            capas.append(suav[1] - suav[3])          # contraste local (más oscuro/verde que el entorno)
    for s in (2, 5):                                   # textura: desviación local
        m, m2 = ndi.gaussian_filter(lum, s), ndi.gaussian_filter(lum * lum, s)
        capas.append(np.sqrt(np.maximum(m2 - m * m, 0)))
    for s in (1, 3):
        capas.append(ndi.gaussian_gradient_magnitude(lum, s))
    for s in (3, 6):                                   # hessiano normalizado por escala
        hxx = ndi.gaussian_filter(lum, s, order=(0, 2))
        hyy = ndi.gaussian_filter(lum, s, order=(2, 0))
        hxy = ndi.gaussian_filter(lum, s, order=(1, 1))
        tr, dif = (hxx + hyy) / 2, np.sqrt(((hxx - hyy) / 2) ** 2 + hxy ** 2)
        capas += [(tr + dif) * s * s, (tr - dif) * s * s]
    return np.stack(capas, -1).astype(np.float32)


@dataclass
class Clasificador:
    """Perceptrón de una capa oculta (NumPy). `prob` devuelve P(cauce) por píxel."""
    media: np.ndarray
    escala: np.ndarray
    W1: np.ndarray
    b1: np.ndarray
    W2: np.ndarray
    b2: float

    def prob(self, X: np.ndarray, bloque: int = 400_000) -> np.ndarray:
        forma = X.shape[:-1]
        Xf = X.reshape(-1, X.shape[-1])
        out = np.empty(len(Xf), np.float32)
        for i in range(0, len(Xf), bloque):
            z = (Xf[i:i + bloque] - self.media) / self.escala
            h = np.maximum(z @ self.W1 + self.b1, 0)
            out[i:i + bloque] = 1 / (1 + np.exp(-(h @ self.W2 + self.b2)))
        return out.reshape(forma)

    def guardar(self, ruta) -> None:
        np.savez(ruta, media=self.media, escala=self.escala, W1=self.W1, b1=self.b1,
                 W2=self.W2, b2=self.b2)

    @classmethod
    def cargar(cls, ruta) -> "Clasificador":
        d = np.load(ruta)
        return cls(d["media"], d["escala"], d["W1"], d["b1"], d["W2"], float(d["b2"]))


def entrenar(X: np.ndarray, y: np.ndarray, oculta: int = 32, epocas: int = 12, lote: int = 2048,
             lr: float = 3e-3, l2: float = 1e-4, semilla: int = 0) -> Clasificador:
    """Entropía cruzada con clases balanceadas y Adam."""
    rng = np.random.default_rng(semilla)
    media, escala = X.mean(0), X.std(0) + 1e-6
    Z = ((X - media) / escala).astype(np.float32)
    y = y.astype(np.float32)
    nf = Z.shape[1]
    params = {"W1": rng.normal(0, np.sqrt(2 / nf), (nf, oculta)).astype(np.float32),
              "b1": np.zeros(oculta, np.float32),
              "W2": rng.normal(0, np.sqrt(1 / oculta), oculta).astype(np.float32),
              "b2": np.zeros(1, np.float32)}
    m = {k: np.zeros_like(v) for k, v in params.items()}
    v = {k: np.zeros_like(p) for k, p in params.items()}
    pos = max(float(y.mean()), 1e-6)
    peso = np.where(y > 0.5, 0.5 / pos, 0.5 / max(1 - pos, 1e-6)).astype(np.float32)
    t = 0
    for _ in range(epocas):
        perm = rng.permutation(len(Z))
        for i in range(0, len(Z), lote):
            idx = perm[i:i + lote]
            z, yt, w = Z[idx], y[idx], peso[idx]
            a = z @ params["W1"] + params["b1"]
            h = np.maximum(a, 0)
            p = 1 / (1 + np.exp(-(h @ params["W2"] + params["b2"][0])))
            d_o = w * (p - yt) / w.sum()
            d_h = np.outer(d_o, params["W2"]) * (a > 0)
            grad = {"W2": h.T @ d_o + l2 * params["W2"], "b2": np.array([d_o.sum()], np.float32),
                    "W1": z.T @ d_h + l2 * params["W1"], "b1": d_h.sum(0)}
            t += 1
            for k in params:
                m[k] = 0.9 * m[k] + 0.1 * grad[k]
                v[k] = 0.999 * v[k] + 0.001 * grad[k] ** 2
                params[k] -= (lr * (m[k] / (1 - 0.9 ** t)) /
                              (np.sqrt(v[k] / (1 - 0.999 ** t)) + 1e-8)).astype(np.float32)
    return Clasificador(media.astype(np.float32), escala.astype(np.float32), params["W1"],
                        params["b1"], params["W2"], float(params["b2"][0]))


@dataclass
class Conjunto:
    """Promedio de varios perceptrones entrenados con distinta semilla (resultado más estable)."""
    modelos: list[Clasificador]

    def prob(self, X: np.ndarray) -> np.ndarray:
        return np.mean([m.prob(X) for m in self.modelos], axis=0)

    def guardar(self, ruta) -> None:
        campos = ("media", "escala", "W1", "b1", "W2", "b2")
        np.savez(ruta, n=len(self.modelos), **{f"{c}_{i}": np.asarray(getattr(m, c))
                                                for i, m in enumerate(self.modelos) for c in campos})

    @classmethod
    def cargar(cls, ruta) -> "Conjunto":
        d = np.load(ruta)
        return cls([Clasificador(d[f"media_{i}"], d[f"escala_{i}"], d[f"W1_{i}"], d[f"b1_{i}"],
                                 d[f"W2_{i}"], float(d[f"b2_{i}"])) for i in range(int(d["n"]))])


def entrenar_conjunto(X: np.ndarray, y: np.ndarray, n: int = 5, **kw) -> Conjunto:
    return Conjunto([entrenar(X, y, semilla=s, **kw) for s in range(n)])


def mascara(geom, forma: tuple[int, int], transform: Affine) -> np.ndarray:
    if geom is None or geom.is_empty:
        return np.zeros(forma, bool)
    return features.rasterize([(geom, 1)], out_shape=forma, transform=transform, fill=0,
                              dtype="uint8").astype(bool)


def muestrear_etiquetas(X: np.ndarray, positivos: np.ndarray, negativos: np.ndarray,
                        n_pos: int, n_neg: int, rng) -> tuple[np.ndarray, np.ndarray]:
    ip, ineg = np.flatnonzero(positivos), np.flatnonzero(negativos & ~positivos)
    ip = rng.choice(ip, min(n_pos, ip.size), replace=False) if ip.size else ip
    ineg = rng.choice(ineg, min(n_neg, ineg.size), replace=False) if ineg.size else ineg
    Xf = X.reshape(-1, X.shape[-1])
    return np.concatenate([Xf[ip], Xf[ineg]]), np.concatenate([np.ones(ip.size), np.zeros(ineg.size)])


# --- 2. Corrientes continuas a partir de los enlaces del DEM ---------------------------
@dataclass
class Corriente:
    linea: LineString          # aguas arriba → aguas abajo
    area_km2: float            # cuenca en la salida
    padre: int | None          # corriente a la que desemboca (None = sale del área)


def corrientes(enlaces: list[tuple[LineString, float]], tol_m: float = 1.0) -> list[Corriente]:
    """Encadena enlaces: el último vértice de cada uno es el primero del de aguas abajo.
    En cada confluencia la corriente sigue al afluente de mayor cuenca."""
    n = len(enlaces)
    if n == 0:
        return []
    inicio = np.array([l.coords[0][:2] for l, _ in enlaces])
    abajo = np.full(n, -1)
    for i, (l, _) in enumerate(enlaces):
        d = np.hypot(*(inicio - np.asarray(l.coords[-1][:2])).T)
        d[i] = np.inf
        j = int(np.argmin(d))
        if d[j] <= tol_m:
            abajo[i] = j
    arriba = defaultdict(list)
    for i, j in enumerate(abajo):
        if j >= 0:
            arriba[int(j)].append(i)
    salida: list[Corriente] = []
    pendientes = [(int(i), None) for i in sorted(np.flatnonzero(abajo < 0), key=lambda k: -enlaces[k][1])]
    while pendientes:
        cola, padre = pendientes.pop(0)
        cadena, actual, ramas = [cola], cola, []
        while arriba[actual]:
            ups = sorted(arriba[actual], key=lambda k: -enlaces[k][1])
            ramas += ups[1:]
            cadena.append(ups[0])
            actual = ups[0]
        coords: list = []
        for k in reversed(cadena):
            c = [p[:2] for p in enlaces[k][0].coords]
            coords += c if not coords else c[1:]
        salida.append(Corriente(LineString(coords), float(enlaces[cola][1]), padre))
        pendientes += [(r, len(salida) - 1) for r in ramas]
    return salida


# --- 3. Eje y bordes que siguen la foto ------------------------------------------------
@dataclass
class Afinado:
    eje: LineString
    izquierda: LineString | MultiLineString   # margen izquierda (mirando aguas abajo), tramos visibles
    derecha: LineString | MultiLineString
    cauce: object                              # (Multi)Polygon de los tramos visibles
    eje_visible: MultiLineString               # partes del eje donde la foto muestra el cauce
    visible: float                             # fracción del eje con cauce visible en la foto
    desplazamiento_m: float                    # mediana de |eje afinado − eje DEM|


def _remuestrear(linea: LineString, paso: float) -> np.ndarray:
    d = np.append(np.arange(0, linea.length, paso), linea.length)
    return shapely.get_coordinates(shapely.line_interpolate_point(linea, d))


def _normales(pts: np.ndarray) -> np.ndarray:
    t = np.gradient(pts, axis=0)
    t /= np.maximum(np.hypot(t[:, 0], t[:, 1]), 1e-9)[:, None]
    return np.column_stack([-t[:, 1], t[:, 0]])           # a la izquierda del sentido de avance


def valores_en(mapa: np.ndarray, transform: Affine, xy: np.ndarray) -> np.ndarray:
    """Interpolación bilineal de `mapa` en puntos (…, 2); NaN fuera de la imagen."""
    col = (xy[..., 0] - transform.c) / transform.a - 0.5
    fila = (xy[..., 1] - transform.f) / transform.e - 0.5
    v = ndi.map_coordinates(mapa, [fila.ravel(), col.ravel()], order=1, mode="constant", cval=np.nan)
    return v.reshape(xy.shape[:-1])


def viterbi(costo: np.ndarray, salto: int = 2, pena: float = 0.15) -> np.ndarray:
    """Camino de costo mínimo de la primera a la última fila de `costo` (estaciones ×
    desplazamientos), moviéndose como mucho `salto` columnas por estación."""
    n, m = costo.shape
    D = costo[0].astype(np.float64)
    atras = np.zeros((n, m), np.int8)
    for i in range(1, n):
        mejor = np.full(m, np.inf)
        arg = np.zeros(m, np.int8)
        for s in range(-salto, salto + 1):
            cand = np.full(m, np.inf)
            if s >= 0:
                cand[s:] = D[:m - s] + pena * s
            else:
                cand[:s] = D[-s:] - pena * s
            mejora = cand < mejor
            mejor[mejora], arg[mejora] = cand[mejora], s
        D = mejor + costo[i]
        atras[i] = arg
    j = int(np.argmin(D))
    camino = np.empty(n, np.int64)
    for i in range(n - 1, -1, -1):
        camino[i] = j
        j -= int(atras[i, j])
    return camino


def _tramos(visible: np.ndarray, minimo: int) -> list[slice]:
    cambios = np.flatnonzero(np.diff(np.r_[0, visible.astype(np.int8), 0]))
    return [slice(a, b) for a, b in zip(cambios[::2], cambios[1::2]) if b - a >= minimo]


def afinar(linea: LineString, P: np.ndarray, transform: Affine, radio_m: float = 70.0,
           paso_m: float = 2.0, suavizado_ref_m: float = 15.0, umbral: float = 0.4,
           semiancho_min_m: float = 3.0, semiancho_max_m: float = 35.0, max_relativo: float = 2.0,
           prior: float = 1.0, centrado_m: float = 3.0, tramo_min_m: float = 60.0,
           visible_min: float = 0.6) -> Afinado | None:
    pts = _remuestrear(linea, paso_m)
    if len(pts) < 10:
        return None
    ref = ndi.gaussian_filter1d(pts, suavizado_ref_m / paso_m, axis=0, mode="nearest")
    n = _normales(ref)
    off = np.arange(-radio_m, radio_m + 0.5, 1.0)
    Pq = valores_en(P, transform, ref[:, None, :] + off[None, :, None] * n[:, None, :])
    # Suavizado también a lo ancho: en un cauce ancho el camino va por el centro y no por
    # una calle o pista angosta que corre pegada a la orilla.
    Pq = ndi.gaussian_filter(np.where(np.isfinite(Pq), Pq, 0.5), (1.5, centrado_m))
    costo = -np.log(np.clip(Pq, 0.02, 1.0)) + prior * (off / radio_m) ** 2
    o = ndi.gaussian_filter1d(off[viterbi(costo)], 3.0, mode="nearest")
    eje = ref + o[:, None] * n
    eje = ndi.gaussian_filter1d(eje, 1.0, axis=0, mode="nearest")

    # Bordes: desde el eje, hasta dónde sigue el cauce a cada lado.
    n2 = _normales(eje)
    off2 = np.arange(-semiancho_max_m, semiancho_max_m + 0.5, 1.0)
    P2 = valores_en(P, transform, eje[:, None, :] + off2[None, :, None] * n2[:, None, :])
    en_imagen = np.isfinite(P2[:, len(off2) // 2])
    P2 = ndi.gaussian_filter(np.where(np.isfinite(P2), P2, 0.0), (3.0, 1.0))
    c0 = len(off2) // 2
    dentro = P2 >= umbral

    def _hasta(lado: np.ndarray) -> np.ndarray:
        fuera = ~lado
        k = np.argmax(fuera, axis=1).astype(float)
        k[~fuera.any(1)] = lado.shape[1] - 1
        return k

    # Tramos con cauce visible: el eje cae en zona de cauce (promedio móvil, σ = 10 m).
    vis = ndi.gaussian_filter1d(dentro[:, c0].astype(float), 10 / paso_m, mode="nearest") >= 0.5
    vis &= en_imagen
    fraccion = float(vis[en_imagen].mean()) if en_imagen.any() else 0.0
    if fraccion < visible_min:        # la foto casi no muestra cauce: no se delimita nada
        vis[:] = False

    # Semiancho a cada lado; una calle o un descampado que cruza el cauce no debe ensancharlo:
    # se recorta a `max_relativo` veces el semiancho típico del cauce y se suaviza (~30 m).
    izq, der = _hasta(dentro[:, c0:]), _hasta(dentro[:, c0::-1])
    tipico = float(np.median(np.r_[izq[vis], der[vis]])) if vis.any() else semiancho_min_m
    tope = min(semiancho_max_m, max(semiancho_min_m, max_relativo * tipico))
    suave = lambda h: ndi.gaussian_filter1d(ndi.median_filter(np.minimum(h, tope), 15, mode="nearest"),
                                            5.0, mode="nearest")
    izq = np.clip(suave(izq), semiancho_min_m, tope)
    der = np.clip(suave(der), semiancho_min_m, tope)
    borde_i, borde_d = eje + izq[:, None] * n2, eje - der[:, None] * n2
    tramos = _tramos(vis, int(tramo_min_m / paso_m))
    partes = [q for s in tramos
              for q in shapely.get_parts(shapely.make_valid(Polygon(np.vstack([borde_i[s], borde_d[s][::-1]]))))
              if q.geom_type == "Polygon" and q.area > 1]
    cauce = unary_union(partes) if partes else Polygon()
    lineas = lambda b: MultiLineString([b[s] for s in tramos]) if tramos else MultiLineString()
    return Afinado(LineString(eje), lineas(borde_i), lineas(borde_d), cauce, lineas(eje), fraccion,
                   float(np.median(np.abs(o))))


def unir_afluentes(ejes: list[LineString], padres: list[int | None], max_m: float = 30.0) -> list[LineString]:
    """Prolonga cada afluente hasta el eje afinado de la corriente que lo recibe."""
    salida = list(ejes)
    for i, (e, p) in enumerate(zip(ejes, padres)):
        if p is None or e is None or ejes[p] is None:
            continue
        fin = shapely.Point(e.coords[-1])
        destino = ejes[p].interpolate(ejes[p].project(fin))
        if 0 < fin.distance(destino) <= max_m:
            salida[i] = LineString(list(e.coords) + [destino.coords[0]])
    return salida
