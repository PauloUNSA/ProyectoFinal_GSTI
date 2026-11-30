"""Pruebas de la carpeta delimitador_cauces: de un GeoTIFF a los límites del visor."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import LineString, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from motor import delimitar_archivo  # noqa: E402
from motor.proceso import _sin_rizos  # noqa: E402


class ModeloFijo:
    """Hace de clasificador: P = 0,95 en los píxeles verdes (el cauce) y 0,05 fuera."""
    def prob(self, X):
        return np.where(X[..., 5] > 0.1, 0.95, 0.05).astype(np.float32)   # rasgo 5: verdor a 1 m


class TestDelimitador(unittest.TestCase):
    def test_de_geotiff_a_limites_del_visor(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            # Foto sintética de 400 × 300 m (0,5 m/px, UTM 19S): suelo gris con un cauce verde.
            filas, cols = 800, 600
            y = (np.arange(filas) + 0.5) * 0.5
            centro = 150 + 25 * np.sin(y / 60)
            x = (np.arange(cols) + 0.5) * 0.5
            cauce = np.abs(x[None, :] - centro[:, None]) <= 8
            rgb = np.where(cauce[None], np.array([60, 140, 60])[:, None, None], 150).astype(np.uint8)
            x0, y0 = 228000.0, 8189000.0
            with rasterio.open(d / "foto.tif", "w", driver="GTiff", height=filas, width=cols, count=3,
                               dtype="uint8", crs="EPSG:32719", transform=from_origin(x0, y0, 0.5, 0.5)) as f:
                f.write(rgb)
            # Línea de partida recta y corrida 30 m, de norte (aguas arriba) a sur, en WGS84.
            from pyproj import Transformer
            t = Transformer.from_crs("EPSG:32719", "EPSG:4326", always_xy=True)
            linea = [t.transform(x0 + 180, y0 - k) for k in (10, 390)]
            (d / "linea.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
                {"type": "Feature", "properties": {}, "geometry": {"type": "LineString", "coordinates": linea}}]}))

            r = delimitar_archivo(d / "foto.tif", d / "res", cauces=d / "linea.geojson", modelo=ModeloFijo(),
                                  figura=False, aviso=lambda _: None)
            self.assertEqual(r["corrientes"], 1)
            self.assertGreater(r["eje_confirmado_pct"], 90)
            ancho = r["detalle"][0]["tramos"][0]["ancho_medio_m"]
            self.assertAlmostEqual(ancho, 17, delta=4)
            archivos = sorted((d / "res" / "foto" / "limites_visor").glob("*.geojson"))
            self.assertEqual(len(archivos), 1)
            feats = json.loads(archivos[0].read_text(encoding="utf-8"))["features"]
            self.assertEqual(sorted(f["properties"]["bank"] for f in feats), ["Derecha", "Izquierda"])
            self.assertTrue(all(f["geometry"]["type"] == "LineString" for f in feats))
            # Mirando aguas abajo (hacia el sur), la margen derecha queda al oeste.
            xs = {f["properties"]["bank"]: np.mean([c[0] for c in f["geometry"]["coordinates"]]) for f in feats}
            self.assertLess(xs["Derecha"], xs["Izquierda"])
            self.assertTrue(all(shape(f["geometry"]).is_simple for f in feats))

    def test_quita_el_rizo_de_una_curva_cerrada(self):
        rizo = LineString([(0, 0), (10, 0), (12, 2), (11, 3), (10, 2), (9, -1), (20, -1)])
        limpio = _sin_rizos(rizo)
        self.assertTrue(limpio.is_simple)
        self.assertEqual(limpio.coords[0], (0.0, 0.0))
        self.assertEqual(limpio.coords[-1], (20.0, -1.0))


if __name__ == "__main__":
    unittest.main()
