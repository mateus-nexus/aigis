"""
Testes unitarios da logica pura de fatiamento temporal usada pela linha do
tempo preditiva (aigis/data_sources.py). Usa series horarias sinteticas,
sem dependencia de rede — as funcoes testadas aqui nunca fazem chamadas
HTTP, apenas processam listas ja recebidas.
"""

import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from aigis.data_sources import (  # noqa: E402
    _calcular_baseline_historico,
    _localizar_indice_mais_proximo,
    _montar_snapshot_para_indice,
    _percentil,
    _slice,
)


def _serie_sintetica(dias_historico=90, dias_futuro=7):
    agora = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    inicio = agora - timedelta(days=dias_historico)
    total_horas = (dias_historico + dias_futuro) * 24
    timestamps = [(inicio + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(total_horas)]
    return agora, timestamps, total_horas


def test_localizar_indice_mais_proximo_encontra_o_presente():
    agora, timestamps, total_horas = _serie_sintetica()
    indice = _localizar_indice_mais_proximo(timestamps, agora)
    assert abs(indice - 90 * 24) <= 1


def test_slice_ignora_valores_none_e_respeita_limites():
    hourly = {"precipitation": [1.0, None, 3.0, 4.0, None]}
    assert _slice(hourly, "precipitation", 0, 5) == [1.0, 3.0, 4.0]
    assert _slice(hourly, "precipitation", -10, 2) == [1.0]


def test_montar_snapshot_janela_futura_captura_valores_crescentes():
    agora, timestamps, total_horas = _serie_sintetica()
    indice_agora = _localizar_indice_mais_proximo(timestamps, agora)

    hourly = {
        "time": timestamps,
        "precipitation": [1.0] * indice_agora + [i * 0.5 for i in range(total_horas - indice_agora)],
        "temperature_2m": [25.0] * total_horas,
        "wind_gusts_10m": [10.0] * indice_agora + [20 + i * 0.3 for i in range(total_horas - indice_agora)],
        "cape": [200.0] * total_horas,
        "surface_pressure": [1013.0] * total_horas,
        "relative_humidity_2m": [60.0] * total_horas,
        "soil_moisture_0_to_1cm": [0.2] * total_horas,
        "soil_moisture_1_to_3cm": [0.2] * total_horas,
        "soil_moisture_3_to_9cm": [0.2] * total_horas,
        "soil_moisture_9_to_27cm": [0.2] * total_horas,
    }

    snap_agora = _montar_snapshot_para_indice(hourly, indice_agora, "teste", agora, 25.0, 100.0, 30.0)
    snap_48h = _montar_snapshot_para_indice(hourly, indice_agora + 48, "teste", agora, 25.0, 100.0, 30.0)

    # cenario simulado tem chuva e vento crescentes no futuro: o snapshot
    # de +48h deve refletir uma janela de 72h com valores maiores.
    assert snap_48h.precipitacao_acumulada_72h_mm > snap_agora.precipitacao_acumulada_72h_mm
    assert snap_48h.rajada_vento_maxima_72h_kmh > snap_agora.rajada_vento_maxima_72h_kmh
    # linhas de base historicas devem ser identicas entre horizontes (propriedade do passado)
    assert snap_agora.temperatura_percentil_90_historico_c == snap_48h.temperatura_percentil_90_historico_c
    assert snap_agora.precipitacao_media_historica_30d_mm == snap_48h.precipitacao_media_historica_30d_mm


def test_percentil_interpola_corretamente():
    valores = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert _percentil(valores, 0.0) == 10.0
    assert _percentil(valores, 100.0) == 50.0
    assert _percentil(valores, 50.0) == 30.0


def test_calcular_baseline_historico_sem_dados_retorna_none():
    p90, media = _calcular_baseline_historico({"precipitation": [], "temperature_2m": []}, 0)
    assert p90 is None
    assert media is None
