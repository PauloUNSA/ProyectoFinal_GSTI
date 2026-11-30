"""Archivos de resultado: GeoJSON (EPSG:4326), límites en el formato del visor y una vista PNG."""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import shapely  # noqa: E402
from matplotlib import patheffects as pe  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from pyproj import Transformer  # noqa: E402
from shapely.geometry import mapping  # noqa: E402

FUENTE = "delimitador_cauces"
AVISO = ("Delimitación automática a partir de la imagen satelital y del DEM. Sirve como guía donde "
         "no hay hitos; no es un límite oficial de faja marginal (ANA).")
# Colores del visor
ROJO, DERECHA, IZQUIERDA, CENTRAL = "#dc2626", "#216aab", "#6b4ca0", "#07838a"

def _escribir(ruta: Path, elementos, crs: str, extra: dict | None = None) -> None:
    t = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    feats = []
    for k, (geom, props) in enumerate(elementos):
        if geom is None or geom.is_empty:
            continue
        g = shapely.set_precision(shapely.transform(geom, t.transform, interleaved=False), 1e-7)
        f = {"type": "Feature", "properties": props, "geometry": mapping(g)}
        if "id" in props:
            f["id"] = props["id"]
        feats.append(f)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", **(extra or {}), "features": feats}, f, ensure_ascii=False)

def _props(c: dict) -> dict:
    return {"corriente": c["corriente"], "area_cuenca_km2": round(c["area_cuenca_km2"], 2),
            "visible_pct": round(c["visible"] * 100, 1)}

def exportar(carpeta: Path, img, corrientes: list[dict]) -> list[Path]:
    """Escribe eje, cauce, bordes y un archivo de límites del visor por tramo. Devuelve estos últimos."""
    carpeta.mkdir(parents=True, exist_ok=True)
    crs = img.crs
    _escribir(carpeta / "eje.geojson",
              [(c["eje_visible"], {**_props(c), "tipo": "confirmado_por_la_foto"}) for c in corrientes] +
              [(c["eje_sin_confirmar"], {**_props(c), "tipo": "sin_confirmar"}) for c in corrientes], crs)
    _escribir(carpeta / "cauce.geojson",
              [(t["cauce"], {**_props(c), "tramo": k + 1, "ancho_medio_m": _ancho(t)})
               for c in corrientes for k, t in enumerate(c["tramos"])], crs)
    _escribir(carpeta / "bordes.geojson",
              [(t[lado], {**_props(c), "tramo": k + 1, "bank": banco})
               for c in corrientes for k, t in enumerate(c["tramos"])
               for lado, banco in (("izquierda", "Izquierda"), ("derecha", "Derecha"))], crs)

    # Un archivo por tramo, con una línea Derecha y una Izquierda: lo mismo que el visor
    # espera de los hitos ANA (limites-faja-*.geojson), para dibujar la franja roja y amarilla.
    visor = carpeta / "limites_visor"
    for viejo in visor.glob("*.geojson") if visor.exists() else []:
        viejo.unlink()
    rutas = []
    for c in corrientes:
        for k, t in enumerate(c["tramos"]):
            base = f"auto-{img.nombre}-c{c['corriente']}-t{k + 1}"
            comun = {**_props(c), "tramo": k + 1, "role": "outer_faja_limit_auto", "source": FUENTE,
                     "longitud_m": round(t["derecha"].length), "ancho_medio_m": _ancho(t)}
            ruta = visor / f"c{c['corriente']:02d}_tramo{k + 1}.geojson"
            _escribir(ruta, [(t["derecha"], {"id": f"{base}-R", "bank": "Derecha", **comun}),
                             (t["izquierda"], {"id": f"{base}-L", "bank": "Izquierda", **comun})], crs,
                      {"name": f"Límites automáticos · {img.nombre} · corriente {c['corriente']} tramo {k + 1}",
                       "metadata": {"source": FUENTE, "imagen": img.nombre, "geometry_role":
                                    "Dos líneas exteriores (margen derecha e izquierda mirando aguas abajo).",
                                    "aviso": AVISO}})
            rutas.append(ruta)
    return rutas

def _ancho(t: dict) -> float:
    eje = (t["izquierda"].length + t["derecha"].length) / 2
    return round(t["cauce"].area / eje, 1) if eje else 0.0

def resumen(img, corrientes: list[dict]) -> dict:
    largo = sum(c["eje"].length for c in corrientes)
    visible = sum(c["eje_visible"].length for c in corrientes)
    return {
        "imagen": img.nombre, "crs": img.crs, "resolucion_original_m": round(img.res_original_m, 2),
        "area_km2": round(img.area.area / 1e6, 3), "corrientes": len(corrientes),
        "tramos_delimitados": sum(len(c["tramos"]) for c in corrientes),
        "eje_km": round(largo / 1000, 2), "eje_confirmado_pct": round(visible / largo * 100, 1) if largo else 0.0,
        "cauce_ha": round(sum(c["cauce"].area for c in corrientes) / 1e4, 2),
        "detalle": [{**_props(c), "eje_m": round(c["eje"].length), "eje_confirmado_m": round(c["eje_visible"].length),
                     "desplazamiento_desde_dem_m": round(c["desplazamiento_m"], 1),
                     "tramos": [{"tramo": k + 1, "longitud_m": round(t["derecha"].length),
                                 "ancho_medio_m": _ancho(t)} for k, t in enumerate(c["tramos"])]}
                    for c in corrientes],
        "aviso": AVISO}

# --- Vista: foto original | foto con la delimitación ----------------------------------------------
def _lineas(ax, geoms, color, lw, estilo="-", halo="white"):
    for g in geoms:
        for p in shapely.get_parts(g):
            if p.geom_type != "LineString" or p.is_empty:
                continue
            x, y = p.xy
            ax.plot(x, y, estilo, color=color, lw=lw, solid_capstyle="round",
                    path_effects=[pe.Stroke(linewidth=lw + 2.2, foreground=halo), pe.Normal()])

def _relleno(ax, geom, color, alfa):
    for p in shapely.get_parts(geom):
        if p.geom_type == "Polygon" and not p.is_empty:
            x, y = p.exterior.xy
            ax.fill(x, y, color=color, alpha=alfa, lw=0)

def vista(ruta: Path, img, corrientes: list[dict], titulo: str | None = None) -> None:
    xmin, xmax, ymin, ymax = img.extension
    alto_ancho = (ymax - ymin) / max(xmax - xmin, 1)
    ancho_pan = 6.5 if alto_ancho <= 1.4 else max(3.2, 9.0 / alto_ancho)
    fig, axs = plt.subplots(1, 2, figsize=(2 * ancho_pan + 0.4, ancho_pan * alto_ancho + 1.6))
    for ax, sub in zip(axs, ("Foto original", "Delimitación automática")):
        ax.imshow(img.rgb, extent=img.extension, interpolation="lanczos")
        ax.set_xlim(xmin, xmax)
        ax.set_ylim(ymin, ymax)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(sub, fontsize=11, loc="left")
    ax = axs[1]
    for c in corrientes:
        _relleno(ax, c["cauce"], ROJO, 0.33)
    _lineas(ax, [c["eje_sin_confirmar"] for c in corrientes], "white", 1.2, "--", halo="#222222")
    _lineas(ax, [c["eje_visible"] for c in corrientes], CENTRAL, 1.3)
    _lineas(ax, [t["izquierda"] for c in corrientes for t in c["tramos"]], IZQUIERDA, 1.8)
    _lineas(ax, [t["derecha"] for c in corrientes for t in c["tramos"]], DERECHA, 1.8)
    # escala
    largo = next(v for v in (2000, 1000, 500, 200, 100, 50) if v <= (xmax - xmin) / 4)
    x0, y0 = xmin + (xmax - xmin) * 0.05, ymin + (ymax - ymin) * 0.04
    ax.plot([x0, x0 + largo], [y0, y0], color="white", lw=3, solid_capstyle="butt",
            path_effects=[pe.Stroke(linewidth=5, foreground="#222222"), pe.Normal()])
    ax.text(x0 + largo / 2, y0 + (ymax - ymin) * 0.03, f"{largo} m", color="white", ha="center",
            fontsize=8, path_effects=[pe.withStroke(linewidth=2, foreground="#222222")])
    leyenda = [Patch(color=ROJO, alpha=0.33, label="Cauce delimitado"),
               Line2D([], [], color=DERECHA, lw=2, label="Margen derecha"),
               Line2D([], [], color=IZQUIERDA, lw=2, label="Margen izquierda"),
               Line2D([], [], color=CENTRAL, lw=1.5, label="Eje confirmado por la foto"),
               Line2D([], [], color="#555555", lw=1.2, ls="--", label="Posible cauce que la foto no confirma")]
    fig.legend(handles=leyenda, loc="lower center", ncol=3, fontsize=8.5, frameon=False)
    alto = fig.get_figheight()
    fig.suptitle(titulo or img.nombre, fontsize=13, x=0.01, y=1 - 0.12 / alto, ha="left", va="top")
    fig.subplots_adjust(left=0.01, right=0.99, top=1 - 0.85 / alto, bottom=0.9 / alto, wspace=0.03)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(ruta, dpi=150)
    plt.close(fig)
