"""Por dónde buscar el cauce: la red del DEM incluida (Arequipa), una red calculada desde
otro DEM, o líneas dibujadas a mano / tomadas de OpenStreetMap."""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import rasterio
import shapely
from pyproj import Transformer
from rasterio.warp import Resampling, calculate_default_transform, reproject
from shapely.geometry import LineString, mapping, shape


from . import hidrologia as hd

CARPETA = Path(__file__).resolve().parents[1]
RED_INCLUIDA = CARPETA / "red" / "cauces_arequipa.geojson"
CACHE = CARPETA / "red" / "cache"
AREA_MIN_KM2 = 0.5          # cuenca mínima para considerar una quebrada (igual que el proyecto)


def _proyectar(origen: str, destino: str):
    t = Transformer.from_crs(origen, destino, always_xy=True)
    return lambda g: shapely.transform(g, t.transform, interleaved=False)


def _partes(g):
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type == "MultiLineString":
        return list(g.geoms)
    return []


def leer_lineas(ruta: Path, crs: str, area_min_km2: float = 0.0) -> list[tuple[LineString, float]]:
    """GeoJSON de líneas → [(línea en `crs`, área de cuenca km²)]. Sin área: 0."""
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    origen = (datos.get("crs") or {}).get("properties", {}).get("name", "EPSG:4326")
    if "CRS84" in origen:
        origen = "EPSG:4326"
    a_crs = _proyectar(origen, crs)
    salida = []
    for ft in datos.get("features", []):
        area = float((ft.get("properties") or {}).get("area_cuenca_km2") or 0.0)
        if ft.get("geometry") and area >= area_min_km2:
            salida += [(a_crs(p), area) for p in _partes(shape(ft["geometry"])) if p.length > 0]
    return salida


def _escribir_lineas(ruta: Path, lineas, crs: str) -> None:
    a_wgs = _proyectar(crs, "EPSG:4326")
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"area_cuenca_km2": round(a, 3)}, "geometry": mapping(a_wgs(l))}
            for l, a in lineas]}, f)


def red_incluida(crs: str) -> list[tuple[LineString, float]]:
    return leer_lineas(RED_INCLUIDA, crs, AREA_MIN_KM2)


def _leer_dem(ruta: Path, crs: str):
    """DEM en `crs` (se reproyecta a 30 m si viene en grados u otro sistema)."""
    with rasterio.open(ruta) as src:
        mismo = src.crs is not None and src.crs.to_string() == crs
        if mismo:
            z = src.read(1).astype(np.float64)
            if src.nodata is not None and np.isfinite(src.nodata):
                z[z == src.nodata] = np.nan
            return z, src.transform, float(src.res[0])
        res = float(src.res[0]) if src.crs.is_projected else 30.0
        transform, ancho, alto = calculate_default_transform(src.crs, crs, src.width, src.height,
                                                             *src.bounds, resolution=res)
        z = np.full((alto, ancho), np.nan, np.float64)
        reproject(rasterio.band(src, 1), z, src_transform=src.transform, src_crs=src.crs,
                  src_nodata=src.nodata, dst_transform=transform, dst_crs=crs, dst_nodata=np.nan,
                  resampling=Resampling.bilinear)
        return z, transform, res


def _lineas_por_enlace(enlace, largo, receptor, transform, nc):
    e = enlace.ravel()
    sel = np.flatnonzero(e >= 0)
    orden = sel[np.lexsort((largo.ravel()[sel], e[sel]))]
    grupos = np.split(orden, np.flatnonzero(np.diff(e[orden])) + 1)
    filas, cols = np.divmod(np.arange(e.size), nc)
    x = transform.c + (cols + 0.5) * transform.a
    y = transform.f + (filas + 0.5) * transform.e
    lineas = {}
    for g in grupos:
        idx = list(g)
        fin = receptor[idx[-1]]
        if fin >= 0:
            idx.append(int(fin))
        if len(idx) >= 2:
            lineas[int(e[g[0]])] = LineString(np.column_stack([x[idx], y[idx]]))
    return lineas


def red_desde_dem(ruta_dem: Path, crs: str, area_min_km2: float = AREA_MIN_KM2,
                  aviso=print) -> list[tuple[LineString, float]]:
    """Cauces del DEM (D8 sobre el DEM rellenado). El resultado se guarda en red/cache/."""
    ruta_dem = Path(ruta_dem)
    st = ruta_dem.stat()
    clave = f"{ruta_dem.stem}_{st.st_size}_{int(st.st_mtime)}_{crs.replace(':', '')}_{area_min_km2:g}.geojson"
    cache = CACHE / clave
    if cache.exists():
        return leer_lineas(cache, crs)
    z, transform, res = _leer_dem(ruta_dem, crs)
    if z.size > 4_000_000:
        aviso(f"  El DEM tiene {z.size / 1e6:.1f} millones de celdas: el cálculo puede tardar varios "
              "minutos (solo la primera vez). Recórtalo a la cuenca si es mucho más grande que la zona.")
    t0 = time.time()
    validos = np.isfinite(z)
    zf = hd.rellenar_depresiones(z)
    rec = hd.direcciones_d8(zf, res)
    orden = hd.orden_aguas_abajo(zf)
    acc, _ = hd.acumulacion(rec, orden, res * res, validos, hd.celdas_borde(validos))
    acc_km2 = (acc / 1e6).reshape(z.shape)
    cauce = validos & (acc_km2 >= area_min_km2)
    enlace, _, largo = hd.tramos_de_cauce(cauce, rec, orden, res, 1e12)
    lineas = _lineas_por_enlace(enlace, largo, rec, transform, z.shape[1])
    area = np.zeros(int(enlace.max()) + 1 if lineas else 0)
    if lineas:
        np.maximum.at(area, enlace[cauce], acc_km2[cauce])
    salida = [(l, float(area[e])) for e, l in lineas.items()]
    _escribir_lineas(cache, salida, crs)
    aviso(f"  Red de cauces del DEM: {len(salida)} enlaces ({time.time() - t0:.0f} s; guardada en red/cache)")
    return salida
