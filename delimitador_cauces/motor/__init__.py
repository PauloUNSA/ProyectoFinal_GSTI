"""Delimitador de cauces: afina con la foto satelital las quebradas que marca el DEM.

Uso desde Python:
    from motor import delimitar_archivo
    resumen = delimitar_archivo("foto.tif", "resultados/")
"""
from __future__ import annotations

import json
from pathlib import Path

from . import red as _red
from .entrada import RES_MAX_M, Imagen, leer_imagen
from .proceso import cargar_modelo, delimitar, probabilidad
from .salida import exportar, resumen, vista

__all__ = ["delimitar_archivo", "leer_imagen", "cargar_modelo", "probabilidad", "delimitar", "Imagen"]


def delimitar_archivo(imagen, salida, dem=None, cauces=None, modelo=None, figura=True,
                      aviso=print, **ajustes) -> dict:
    """Delimita los cauces de una imagen GeoTIFF y escribe los resultados en salida/<imagen>/."""
    img = leer_imagen(Path(imagen))
    if img.res_original_m > RES_MAX_M:
        aviso(f"  Aviso: la imagen tiene píxeles de {img.res_original_m:.1f} m; el modelo se entrenó con "
              "fotos de 0,5 m y con píxeles gruesos el resultado es poco fiable.")
    if cauces:
        lineas, origen = _red.leer_lineas(Path(cauces), img.crs), f"líneas de {Path(cauces).name}"
    elif dem:
        lineas, origen = _red.red_desde_dem(Path(dem), img.crs, aviso=aviso), f"DEM {Path(dem).name}"
    else:
        lineas, origen = _red.red_incluida(img.crs), "red del DEM incluida (Arequipa)"
    if not any(l.intersects(img.area.buffer(200)) for l, _ in lineas):
        raise ValueError(f"Ningún cauce de la {origen} pasa por {img.nombre}. Fuera de Arequipa usa "
                         "--dem (un DEM que cubra la cuenca) o --cauces (líneas del cauce).")
    if not hasattr(modelo, "prob"):          # ruta o nada: se carga (el incluido por defecto)
        modelo = cargar_modelo(Path(modelo)) if modelo else cargar_modelo()
    P = probabilidad(img, modelo)
    corrientes = delimitar(img, lineas, P, **ajustes)
    carpeta = Path(salida) / img.nombre
    exportar(carpeta, img, corrientes)
    r = resumen(img, corrientes)
    r["cauces_de_partida"] = origen
    if figura:
        vista(carpeta / "vista.png", img, corrientes)
    with open(carpeta / "resumen.json", "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=2)
    return r
