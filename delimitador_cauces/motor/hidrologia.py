"""Hidrología sobre DEM: relleno, D8, acumulación, HAND y tramos de cauce.

Implementación propia con numpy/scipy para que cada paso pueda revisarse:

* Relleno de depresiones: Priority-Flood + ε (Barnes, Lehman y Mulla, 2014).
* Direcciones de flujo: D8 por máxima pendiente sobre el DEM rellenado.
* Acumulación: recorrido en orden topológico (de mayor a menor cota).
* HAND (Height Above Nearest Drainage; Rennó et al., 2008): desnivel entre
  cada celda y el cauce al que drena siguiendo la dirección de flujo.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

VECINOS = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


def rellenar_depresiones(dem: np.ndarray, eps: float = 1e-3) -> np.ndarray:
    """Elimina sumideros: toda celda interior queda con un vecino más bajo."""
    z = np.array(dem, dtype=np.float64)
    nodata = ~np.isfinite(z)
    nr, nc = z.shape
    semilla = np.zeros(z.shape, bool)
    semilla[0, :] = semilla[-1, :] = semilla[:, 0] = semilla[:, -1] = True
    if nodata.any():
        semilla |= ndimage.binary_dilation(nodata, structure=np.ones((3, 3), bool))
    semilla &= ~nodata

    zf = z.ravel().tolist()
    cerrado = (nodata | semilla).ravel().tolist()
    cola = [(zf[i], i) for i in np.flatnonzero(semilla).tolist()]
    heapq.heapify(cola)
    sacar, meter = heapq.heappop, heapq.heappush
    while cola:
        h, i = sacar(cola)
        r, c = divmod(i, nc)
        for dr, dc in VECINOS:
            rr, cc = r + dr, c + dc
            if rr < 0 or rr >= nr or cc < 0 or cc >= nc:
                continue
            j = rr * nc + cc
            if cerrado[j]:
                continue
            cerrado[j] = True
            if zf[j] <= h:
                zf[j] = h + eps
            meter(cola, (zf[j], j))
    salida = np.array(zf).reshape(z.shape)
    salida[nodata] = np.nan
    return salida


def direcciones_d8(zf: np.ndarray, res: float) -> np.ndarray:
    """Índice plano de la celda receptora (−1 = salida del área)."""
    nr, nc = zf.shape
    borde = np.pad(zf, 1, constant_values=np.nan)
    mejor = np.zeros(zf.shape)
    receptor = np.full(zf.shape, -1, dtype=np.int64)
    filas, cols = np.indices(zf.shape)
    with np.errstate(invalid="ignore"):
        for dr, dc in VECINOS:
            vecino = borde[1 + dr:1 + dr + nr, 1 + dc:1 + dc + nc]
            pend = (zf - vecino) / (res * math.hypot(dr, dc))
            m = pend > mejor
            mejor[m] = pend[m]
            receptor[m] = ((filas + dr) * nc + (cols + dc))[m]
    # las celdas del borde son salidas: evita cauces falsos que corren por el marco
    receptor[celdas_borde(np.isfinite(zf))] = -1
    return receptor.ravel()


def orden_aguas_abajo(zf: np.ndarray) -> np.ndarray:
    """Celdas de mayor a menor cota: cada celda aparece antes que su receptora."""
    clave = np.where(np.isfinite(zf), zf, -np.inf).ravel()
    return np.argsort(-clave, kind="stable")


def celdas_borde(validos: np.ndarray) -> np.ndarray:
    """Celdas válidas en el límite del recorte o junto a celdas sin dato."""
    b = np.zeros(validos.shape, bool)
    b[0, :] = b[-1, :] = b[:, 0] = b[:, -1] = True
    b |= ndimage.binary_dilation(~validos, structure=np.ones((3, 3), bool))
    return b & validos


def acumulacion(receptor: np.ndarray, orden: np.ndarray, area_celda: float,
                validos: np.ndarray, borde: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Área drenada (m²) y bandera de cuenca incompleta (toca el borde del recorte)."""
    acc = np.where(validos.ravel(), area_celda, 0.0).tolist()
    incompleta = borde.ravel().tolist()
    rec = receptor.tolist()
    for i in orden.tolist():
        r = rec[i]
        if r >= 0:
            acc[r] += acc[i]
            if incompleta[i]:
                incompleta[r] = True
    return np.array(acc), np.array(incompleta, dtype=bool)


def _paso(i: int, r: int, nc: int, res: float) -> float:
    d = abs(r - i)
    return res if d == 1 or d == nc else res * math.sqrt(2.0)


@dataclass
class Hand:
    hand: np.ndarray       # m sobre el cauce al que drena (NaN fuera de la red)
    destino: np.ndarray    # índice plano de la celda de cauce de llegada (−1 si no llega)
    distancia: np.ndarray  # distancia recorrida por el flujo hasta el cauce (m)


def altura_sobre_drenaje(dem: np.ndarray, receptor: np.ndarray, orden: np.ndarray,
                         cauce: np.ndarray, res: float) -> Hand:
    nc = dem.shape[1]
    n = dem.size
    z = dem.ravel().tolist()
    rec = receptor.tolist()
    es = cauce.ravel().tolist()
    base = [math.nan] * n
    destino = [-1] * n
    dist = [math.inf] * n
    for i in reversed(orden.tolist()):          # de aguas abajo hacia aguas arriba
        if es[i]:
            base[i], destino[i], dist[i] = z[i], i, 0.0
            continue
        r = rec[i]
        if r >= 0 and destino[r] >= 0:
            base[i] = base[r]
            destino[i] = destino[r]
            dist[i] = dist[r] + _paso(i, r, nc, res)
    base_a = np.array(base).reshape(dem.shape)
    with np.errstate(invalid="ignore"):
        hand = np.maximum(dem - base_a, 0.0)
    return Hand(hand=hand,
                destino=np.array(destino, dtype=np.int64).reshape(dem.shape),
                distancia=np.array(dist).reshape(dem.shape))


def tramos_de_cauce(cauce: np.ndarray, receptor: np.ndarray, orden: np.ndarray,
                    res: float, tramo_m: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Divide la red en enlaces (entre confluencias) y estos en tramos de ~tramo_m.

    Devuelve (enlace, tramo, distancia_en_enlace) por celda; −1 fuera de la red.
    """
    nc = cauce.shape[1]
    es = cauce.ravel()
    n = es.size
    idx = np.flatnonzero(es)
    r = receptor[idx]
    r = r[r >= 0]
    grado = np.bincount(r[es[r]], minlength=n)   # afluentes de cauce que llegan

    enlace = [-1] * n
    largo = [0.0] * n
    rec = receptor.tolist()
    es_l = es.tolist()
    grado_l = grado.tolist()
    siguiente = 0
    for i in orden[es[orden]].tolist():          # de aguas arriba hacia abajo
        if enlace[i] < 0:
            enlace[i] = siguiente
            largo[i] = 0.0
            siguiente += 1
        j = rec[i]
        if j >= 0 and es_l[j] and grado_l[j] == 1:
            enlace[j] = enlace[i]
            largo[j] = largo[i] + _paso(i, j, nc, res)

    enlace_a = np.array(enlace, dtype=np.int64)
    largo_a = np.array(largo)
    tramo = np.full(n, -1, dtype=np.int64)
    if siguiente:
        sel = enlace_a >= 0
        largo_enlace = np.zeros(siguiente)
        np.maximum.at(largo_enlace, enlace_a[sel], largo_a[sel])
        piezas = np.maximum(1, np.round((largo_enlace + res) / tramo_m)).astype(np.int64)
        tam = (largo_enlace + res) / piezas
        e = enlace_a[sel]
        pieza = np.minimum((largo_a[sel] // tam[e]).astype(np.int64), piezas[e] - 1)
        desplaz = np.concatenate([[0], np.cumsum(piezas)[:-1]])
        tramo[sel] = desplaz[e] + pieza
    return enlace_a.reshape(cauce.shape), tramo.reshape(cauce.shape), largo_a.reshape(cauce.shape)
