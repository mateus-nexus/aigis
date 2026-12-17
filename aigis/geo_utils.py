"""
Utilitarios geograficos compartilhados do A.I.GIS.

Isolado em um modulo proprio (sem depender de aigis.config nem de
aigis.data_sources) para poder ser usado por ambos sem criar import
circular: aigis.data_sources ja depende de aigis.config, entao a logica
geografica comum fica aqui, neutra em relacao aos dois.
"""

from __future__ import annotations

import math


def distancia_haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia em quilometros entre duas coordenadas geograficas."""
    raio_terra_km = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lon / 2) ** 2
    )
    c = 2 * math.asin(min(1.0, math.sqrt(a)))
    return raio_terra_km * c
