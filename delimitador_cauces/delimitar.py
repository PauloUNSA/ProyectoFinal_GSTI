"""Delimita quebradas y torrenteras sobre una imagen satelital.

Uso:
    python delimitar.py FOTO.tif [MÁS FOTOS O CARPETAS ...] [opciones]

Ejemplos:
    python delimitar.py ..\\data\\imagery\\chullo\\chullo_rgb.tif
    python delimitar.py ..\\data\\imagery          (todas las .tif)
    python delimitar.py foto_cusco.tif --dem dem_cusco.tif
    python delimitar.py foto.tif --cauces linea_del_cauce.geojson

Por cada imagen escribe en resultados/<imagen>/:
    vista.png              foto original | foto con la delimitación
    limites_visor/*.geojson  margen Derecha + Izquierda por tramo, formato del visor
    cauce.geojson, bordes.geojson, eje.geojson, resumen.json
"""
import argparse
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))

try:
    from motor import delimitar_archivo  # noqa: E402
except ModuleNotFoundError as e:
    sys.exit(f"Falta la librería '{e.name}'. Instala las dependencias con:\n"
             f"    python -m pip install -r \"{AQUI / 'requirements.txt'}\"")

EXTENSIONES = (".tif", ".tiff")


def imagenes(entradas: list[Path]) -> list[Path]:
    rutas = []
    for e in entradas:
        if e.is_dir():
            rutas += sorted(p for p in e.rglob("*") if p.suffix.lower() in EXTENSIONES)
        elif e.exists():
            rutas.append(e)
        else:
            print(f"No existe: {e}")
    return rutas


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("entradas", nargs="+", type=Path, help="GeoTIFF RGB o carpetas con GeoTIFF")
    p.add_argument("--salida", type=Path, default=AQUI / "resultados", help="carpeta de resultados")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dem", type=Path, help="DEM (GeoTIFF) para buscar los cauces fuera de Arequipa")
    g.add_argument("--cauces", type=Path, help="GeoJSON con la línea aproximada del cauce, dibujada "
                                               "aguas arriba → aguas abajo")
    p.add_argument("--modelo", type=Path, help="otro modelo .npz (por defecto modelo/modelo_cauce.npz)")
    p.add_argument("--umbral", type=float, default=0.4,
                   help="probabilidad mínima para considerar un píxel como cauce (0,4)")
    p.add_argument("--visible-min", type=float, default=0.6,
                   help="fracción del recorrido que la foto debe confirmar para delimitar (0,6)")
    p.add_argument("--radio", type=float, default=70.0,
                   help="cuánto puede apartarse el cauce de la línea de partida, en m (70)")
    p.add_argument("--sin-vista", action="store_true", help="no generar vista.png")
    a = p.parse_args()

    rutas = imagenes(a.entradas)
    if not rutas:
        print("No hay imágenes GeoTIFF que procesar.")
        return 1
    modelo = None
    if a.modelo:
        from motor import cargar_modelo
        modelo = cargar_modelo(a.modelo)
    errores = 0
    for ruta in rutas:
        t0 = time.time()
        print(f"· {ruta.name}")
        try:
            r = delimitar_archivo(ruta, a.salida, dem=a.dem, cauces=a.cauces, modelo=modelo,
                                  figura=not a.sin_vista, umbral=a.umbral, visible_min=a.visible_min,
                                  radio_m=a.radio)
        except (ValueError, OSError) as e:
            print(f"  Error: {e}")
            errores += 1
            continue
        print(f"  {r['corrientes']} corriente(s), eje {r['eje_km']} km ({r['eje_confirmado_pct']} % confirmado "
              f"por la foto), {r['tramos_delimitados']} tramo(s) delimitado(s), cauce {r['cauce_ha']} ha "
              f"· {time.time() - t0:.0f} s")
        print(f"  → {a.salida / r['imagen']}")
    return 1 if errores == len(rutas) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
