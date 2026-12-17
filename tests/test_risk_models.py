"""
Testes unitarios dos modelos de risco (aigis/risk_models.py).

Todos os testes usam dados sinteticos, nao dependem de acesso a rede e
verificam tanto o comportamento numerico esperado quanto o tratamento
correto de dados ausentes.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from aigis.risk_models import (  # noqa: E402
    calcular_risco_enchente,
    calcular_risco_incendio,
    calcular_risco_onda_calor,
    calcular_risco_replica_sismica,
    calcular_risco_seca,
    calcular_risco_tempestade,
)


def test_risco_enchente_alto_com_chuva_forte_e_solo_saturado():
    resultado = calcular_risco_enchente(
        precipitacao_72h_mm=180.0,
        umidade_solo_0_1cm=0.42,
        umidade_solo_1_3cm=0.40,
        umidade_solo_3_9cm=0.38,
        vazao_percentil_historico=90.0,
    )
    assert resultado.escore >= 75.0
    assert resultado.confiavel is True


def test_risco_enchente_baixo_com_solo_seco_sem_chuva():
    resultado = calcular_risco_enchente(
        precipitacao_72h_mm=2.0,
        umidade_solo_0_1cm=0.10,
        umidade_solo_1_3cm=0.10,
        umidade_solo_3_9cm=0.12,
        vazao_percentil_historico=10.0,
    )
    assert resultado.escore <= 25.0


def test_risco_enchente_sem_dados_retorna_zero_e_nao_confiavel():
    resultado = calcular_risco_enchente(None, None, None, None, None)
    assert resultado.escore == 0.0
    assert resultado.confiavel is False


def test_risco_tempestade_critico_com_indicadores_extremos():
    resultado = calcular_risco_tempestade(
        rajada_vento_maxima_kmh=140.0,
        queda_pressao_24h_hpa=14.0,
        cape_maximo=2800.0,
    )
    assert resultado.escore >= 75.0


def test_risco_tempestade_baixo_em_condicoes_calmas():
    resultado = calcular_risco_tempestade(
        rajada_vento_maxima_kmh=15.0,
        queda_pressao_24h_hpa=0.5,
        cape_maximo=100.0,
    )
    assert resultado.escore <= 25.0


def test_risco_onda_calor_aumenta_com_excedente_sobre_percentil_90():
    resultado_moderado = calcular_risco_onda_calor(
        temperatura_maxima_72h_c=33.0, percentil_90_historico_c=32.0
    )
    resultado_extremo = calcular_risco_onda_calor(
        temperatura_maxima_72h_c=40.0, percentil_90_historico_c=32.0
    )
    assert resultado_extremo.escore > resultado_moderado.escore


def test_risco_onda_calor_sem_referencia_historica():
    resultado = calcular_risco_onda_calor(temperatura_maxima_72h_c=35.0, percentil_90_historico_c=None)
    assert resultado.confiavel is False
    assert resultado.escore == 0.0


def test_risco_seca_com_deficit_total():
    resultado = calcular_risco_seca(
        precipitacao_30d_mm=0.0, precipitacao_media_historica_30d_mm=120.0
    )
    assert resultado.escore == 100.0


def test_risco_seca_sem_deficit():
    resultado = calcular_risco_seca(
        precipitacao_30d_mm=130.0, precipitacao_media_historica_30d_mm=120.0
    )
    assert resultado.escore == 0.0


def test_risco_incendio_alto_em_condicoes_extremas():
    resultado = calcular_risco_incendio(
        temperatura_atual_c=40.0,
        umidade_relativa_pct=15.0,
        vento_kmh=55.0,
        precipitacao_30d_mm=0.0,
    )
    assert resultado.escore >= 75.0


def test_risco_replica_sismica_zero_para_magnitude_baixa():
    resultado = calcular_risco_replica_sismica(
        magnitude_evento_principal=3.0, horas_desde_evento=5.0, distancia_km=20.0
    )
    assert resultado.escore == 0.0


def test_risco_replica_sismica_positivo_para_evento_recente_forte_e_proximo():
    resultado = calcular_risco_replica_sismica(
        magnitude_evento_principal=7.2, horas_desde_evento=2.0, distancia_km=30.0
    )
    assert resultado.escore > 0.0


def test_risco_replica_sismica_zero_para_evento_distante():
    resultado = calcular_risco_replica_sismica(
        magnitude_evento_principal=6.0, horas_desde_evento=2.0, distancia_km=5000.0
    )
    assert resultado.escore == 0.0
