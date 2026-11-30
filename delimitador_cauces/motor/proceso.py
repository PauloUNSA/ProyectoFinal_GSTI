"""Probabilidad de cauce en la foto y afinado de cada corriente."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.ops import unary_union

from . import afinado as af
from .entrada import Imagen

MODELO = Path(__file__).resolve().parents[1] / "modelo" / "modelo_cauce.npz"
BLOQUE_PX = 1024     # la foto se procesa por bloques para no agotar la memoria
MARGEN_PX = 80       # solape entre bloques (> 4σ del filtro más ancho)


def cargar_modelo(ruta: Path = MODELO) -> af.Conjunto:
    return af.Conjunto.cargar(ruta)


def probabilidad(img: Imagen, modelo: af.Conjunto) -> np.ndarray:
    """P(cauce) por píxel (NaN donde la imagen no tiene dato)."""
    filas, cols = img.valido.shape
    P = np.empty((filas, cols), np.float32)
    for f0 in range(0, filas, BLOQUE_PX):
        for c0 in range(0, cols, BLOQUE_PX):
            f1, c1 = min(f0 + BLOQUE_PX, filas), min(c0 + BLOQUE_PX, cols)
            a, b = max(f0 - MARGEN_PX, 0), max(c0 - MARGEN_PX, 0)
            X = af.rasgos(img.rgb[a:min(f1 + MARGEN_PX, filas), b:min(c1 + MARGEN_PX, cols)])
            P[f0:f1, c0:c1] = modelo.prob(X[f0 - a:f0 - a + f1 - f0, c0 - b:c0 - b + c1 - c0])
    P[~img.valido] = np.nan
    return P


def _recortar(linea: LineString, area) -> LineString | None:
    """Recorta un borde a la imagen sin partirlo: se queda con el tramo continuo de vértices
    (cada 2 m) más largo dentro de ella. `intersection` lo partiría donde el borde se cruza
    a sí mismo en una curva cerrada."""
    xy = np.asarray(linea.coords)
    dentro = shapely.contains_xy(area, xy[:, 0], xy[:, 1])
    if dentro.all():
        return linea
    runs = af._tramos(dentro, 2)
    if not runs:
        return None
    s = max(runs, key=lambda s: s.stop - s.start)
    return LineString(xy[s])


def _sin_rizos(linea: LineString) -> LineString:
    """Quita los rizos que forma un borde en una curva cerrada (el lado de dentro de la
    curva se cruza a sí mismo): se parte la línea en sus cruces y se descartan los lazos."""
    if linea.is_simple:
        return linea
    xy = np.asarray(linea.coords)[:, :2]
    out = [xy[0], xy[1]]
    for p in xy[2:]:
        a = out[-1]
        O = np.asarray(out)
        P0, P1 = O[:-2], O[1:-1]                 # tramos ya trazados, menos el contiguo
        d, e, w = p - a, P1 - P0, P0 - a
        den = d[0] * e[:, 1] - d[1] * e[:, 0]
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (w[:, 0] * e[:, 1] - w[:, 1] * e[:, 0]) / den
            u = (w[:, 0] * d[1] - w[:, 1] * d[0]) / den
        cruce = np.flatnonzero((den != 0) & (t > 0) & (t <= 1) & (u >= 0) & (u < 1))
        if cruce.size:                           # se cerró un lazo: se corta en el cruce
            k = int(cruce[0])
            out = out[:k + 1] + [a + t[k] * d]
        out.append(p)
    return LineString(out)


def delimitar(img: Imagen, lineas: list[tuple[LineString, float]], P: np.ndarray, **ajustes) -> list[dict]:
    """Afina cada corriente que pasa por la imagen. Devuelve, por corriente, el eje, la parte
    confirmada por la foto, el polígono del cauce y los tramos con margen izquierda y derecha."""
    cerca = [(l, a) for l, a in lineas if l.intersects(img.area.buffer(200))]
    cs = af.corrientes(cerca)
    afs = [af.afinar(c.linea, P, img.transform, **ajustes) for c in cs]
    ejes = af.unir_afluentes([a.eje if a else None for a in afs], [c.padre for c in cs])
    salida = []
    for i, (c, a, eje) in enumerate(zip(cs, afs, ejes)):
        if a is None or not eje.intersects(img.area):
            continue
        tramos = []
        for izq, der in zip(a.izquierda.geoms, a.derecha.geoms):
            izq, der = _sin_rizos(izq), _sin_rizos(der)
            poli = shapely.make_valid(Polygon(list(izq.coords) + list(der.coords)[::-1]))
            poli = unary_union([p for p in shapely.get_parts(poli) if p.geom_type == "Polygon" and p.area > 1])
            izq, der = _recortar(izq, img.area), _recortar(der, img.area)
            if izq is None or der is None or poli.is_empty:
                continue
            tramos.append({"izquierda": izq, "derecha": der, "cauce": poli.intersection(img.area)})
        eje_img = eje.intersection(img.area)
        visible = a.eje_visible.intersection(img.area)
        salida.append({
            "corriente": i, "area_cuenca_km2": c.area_km2, "visible": a.visible,
            "desplazamiento_m": a.desplazamiento_m, "eje": eje_img, "eje_visible": visible,
            "eje_sin_confirmar": eje_img.difference(visible.buffer(0.5)) if not visible.is_empty else eje_img,
            "cauce": unary_union([t["cauce"] for t in tramos]) if tramos else Polygon(),
            "tramos": tramos})
    return salida


def bordes(c: dict) -> tuple[MultiLineString, MultiLineString]:
    return (MultiLineString([t["izquierda"] for t in c["tramos"]]),
            MultiLineString([t["derecha"] for t in c["tramos"]]))
