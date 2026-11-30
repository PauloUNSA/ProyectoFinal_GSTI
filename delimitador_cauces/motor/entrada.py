"""Lectura de la imagen satelital a 1 m/píxel en un sistema de coordenadas en metros."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import Affine
from rasterio.vrt import WarpedVRT
from rasterio.warp import calculate_default_transform, transform_bounds
from shapely.geometry import Polygon, box

RES_M = 1.0          # el clasificador se entrenó con fotos de 0,5 m leídas a 1 m/píxel
RES_MAX_M = 2.0      # con píxeles más gruesos el cauce ya no se distingue bien


@dataclass
class Imagen:
    nombre: str
    rgb: np.ndarray            # (filas, columnas, 3) uint8
    valido: np.ndarray         # píxeles con dato
    transform: Affine
    crs: str
    area: Polygon              # extensión de la imagen
    res_original_m: float

    @property
    def extension(self):       # para imshow: (xmin, xmax, ymin, ymax)
        xmin, ymin, xmax, ymax = self.area.bounds
        return xmin, xmax, ymin, ymax


def crs_utm(lon: float, lat: float) -> str:
    zona = int((lon + 180) // 6) + 1
    return f"EPSG:{(32700 if lat < 0 else 32600) + zona}"


def _a_uint8(rgb: np.ndarray, valido: np.ndarray) -> np.ndarray:
    """Imágenes de 16 bits o reflectancias: estira el 2–98 % de cada banda a 0–255."""
    if rgb.dtype == np.uint8:
        return rgb
    salida = np.zeros(rgb.shape, np.uint8)
    for b in range(3):
        v = rgb[..., b][valido].astype(np.float64)
        lo, hi = np.percentile(v, (2, 98)) if v.size else (0, 1)
        salida[..., b] = np.clip((rgb[..., b] - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8)
    return salida


def leer_imagen(ruta: Path, res_m: float = RES_M) -> Imagen:
    ruta = Path(ruta)
    with rasterio.open(ruta) as src:
        if src.crs is None:
            raise ValueError(f"{ruta.name} no está georreferenciada (sin CRS): exporta un GeoTIFF "
                             "con coordenadas.")
        if src.count < 3:
            raise ValueError(f"{ruta.name} tiene {src.count} banda(s); se necesita una foto RGB.")
        en_metros = src.crs.is_projected and (src.crs.linear_units or "").lower() in ("metre", "meter", "m")
        if en_metros:
            # Mismo camino que se usó al entrenar: promedio de píxeles hasta ~1 m.
            crs = src.crs.to_string()
            res_orig = float(src.res[0])
            filas = max(1, round(src.height * src.res[1] / res_m))
            cols = max(1, round(src.width * src.res[0] / res_m))
            metodo = Resampling.average if res_orig < res_m else Resampling.bilinear
            rgb = src.read([1, 2, 3], out_shape=(3, filas, cols), resampling=metodo)
            valido = src.read_masks(1, out_shape=(filas, cols), resampling=Resampling.nearest) > 0
            transform = src.transform * Affine.scale(src.width / cols, src.height / filas)
            area = box(*src.bounds)
        else:
            # Coordenadas geográficas u otras: se reproyecta a la zona UTM de la imagen.
            o, s, e, n = transform_bounds(src.crs, "EPSG:4326", *src.bounds)
            crs = crs_utm((o + e) / 2, (s + n) / 2)
            transform, cols, filas = calculate_default_transform(src.crs, crs, src.width, src.height,
                                                                 *src.bounds, resolution=res_m)
            with WarpedVRT(src, crs=crs, transform=transform, width=cols, height=filas,
                           resampling=Resampling.bilinear) as vrt:
                rgb = vrt.read([1, 2, 3])
                valido = vrt.read_masks(1) > 0
                xmin, ymin, xmax, ymax = vrt.bounds
            area = box(xmin, ymin, xmax, ymax)
            res_orig = float((xmax - xmin) / src.width)     # tamaño aproximado del píxel original
    rgb = np.ascontiguousarray(np.moveaxis(rgb, 0, -1))
    return Imagen(ruta.stem, _a_uint8(rgb, valido), valido, transform, crs, area, res_orig)
