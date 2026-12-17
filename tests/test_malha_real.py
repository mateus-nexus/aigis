"""
Modo "exigir malha real", raio configuravel e teto de nos (aigis/route_resilience.py
e aigis/resilience_service.py).

O ponto: testar com dados reais exige que o fallback sintetico possa ser DESLIGADO.
Com ele ligado, uma falha do OSMnx passa despercebida e quem testa acredita ter
validado o OpenStreetMap quando validou a grade.
"""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import networkx as nx  # noqa: E402

import aigis.resilience_service as rs  # noqa: E402
import aigis.route_resilience as rr  # noqa: E402
from aigis.aggregator import agregar_riscos  # noqa: E402
from aigis.config import Region  # noqa: E402
from aigis.risk_models import RiskScore  # noqa: E402

REGIAO = Region(id="malha_real", nome="Regiao Malha Real", latitude=-23.62, longitude=-45.41)


def _trajetoria():
    av = lambda e: agregar_riscos("malha_real", REGIAO.nome, [RiskScore("enchente", e, True, "", {}), RiskScore("tempestade", 10.0, True, "", {})])  # noqa: E731
    return {0: av(10.0), 24: av(90.0)}


class _OxFalso:
    def __init__(self, grafo=None, erro=None):
        self.grafo, self.erro = grafo, erro
    def graph_from_point(self, *a, **k):
        if self.erro:
            raise self.erro
        return self.grafo


def test_exigir_real_sem_osmnx_falha_com_o_motivo_em_vez_de_cair_na_grade():
    with patch.object(rr, "OSMNX_DISPONIVEL", False):
        try:
            rr.construir_grafo_viario(REGIAO, permitir_fallback=False)
            assert False, "deveria ter levantado RedeViariaIndisponivel"
        except rr.RedeViariaIndisponivel as exc:
            assert "Malha viaria real exigida" in str(exc) and "osmnx nao esta instalado" in str(exc)
        assert rr.construir_grafo_viario(REGIAO)  # com fallback (padrao) segue devolvendo a grade
        assert rr.construir_grafo_viario(REGIAO).graph["sintetico"] is True


def test_falha_do_osmnx_exigindo_real_levanta_com_a_causa_e_com_fallback_cai_na_grade():
    with patch.object(rr, "OSMNX_DISPONIVEL", True), patch.object(rr, "ox", _OxFalso(erro=RuntimeError("Overpass fora do ar"))):
        try:
            rr.construir_grafo_viario(REGIAO, permitir_fallback=False)
            assert False
        except rr.RedeViariaIndisponivel as exc:
            assert "OSMnx falhou: Overpass fora do ar" in str(exc)
        assert rr.construir_grafo_viario(REGIAO, permitir_fallback=True).graph["sintetico"] is True


def test_osmnx_funcionando_devolve_malha_real_marcada_como_tal():
    g = nx.MultiDiGraph()
    g.add_node(1, y=-23.62, x=-45.41)
    with patch.object(rr, "OSMNX_DISPONIVEL", True), patch.object(rr, "ox", _OxFalso(grafo=g)):
        grafo = rr.construir_grafo_viario(REGIAO, permitir_fallback=False)
    assert grafo.graph["sintetico"] is False and grafo.graph["fonte"] == "osmnx"


def test_variaveis_de_ambiente():
    for valor, esperado in (("1", True), ("true", True), ("SIM", True), ("0", False), ("", False), ("nao", False)):
        with patch.dict(os.environ, {"AIGIS_EXIGIR_MALHA_REAL": valor}):
            assert rs.exigir_malha_real() is esperado, valor
    casos = {"1.0": 1.0, "1,5": 1.5, "99": 5.0, "0.01": 0.2, "abc": 3.0, "": 3.0}
    for valor, esperado in casos.items():
        with patch.dict(os.environ, {"AIGIS_RAIO_BUSCA_KM": valor}):
            assert rs.limiares_padrao().raio_busca_km == esperado, valor


def test_analisar_ponto_exigindo_real_nao_devolve_analise_nem_alerta_de_grade_sintetica():
    rs._cache.clear()
    with patch.object(rr, "OSMNX_DISPONIVEL", False):
        analise = rs.analisar_ponto(REGIAO, _trajetoria(), exigir_real=True)
    assert "Malha viaria real exigida" in analise.aviso
    assert analise.isolamento is None and analise.alerta is None and analise.fonte_malha is None


def test_variavel_de_ambiente_liga_o_modo_exigir_real_no_analisar_ponto():
    rs._cache.clear()
    with patch.object(rr, "OSMNX_DISPONIVEL", False), patch.dict(os.environ, {"AIGIS_EXIGIR_MALHA_REAL": "1"}):
        analise = rs.analisar_ponto(REGIAO, _trajetoria())
    assert "Malha viaria real exigida" in analise.aviso


def test_grade_guardada_sem_exigencia_nao_e_servida_a_quem_exige_malha_real():
    rs._cache.clear()
    plano = lambda coords: [500.0] * len(coords)  # noqa: E731
    with patch.object(rr, "OSMNX_DISPONIVEL", False), patch.object(rr, "buscar_elevacoes", plano):
        primeira = rs.analisar_ponto(REGIAO, _trajetoria(), exigir_real=False)
        segunda = rs.analisar_ponto(REGIAO, _trajetoria(), exigir_real=True)
    assert primeira.fonte_malha == "grade_sintetica"
    assert segunda.isolamento is None and "Malha viaria real exigida" in segunda.aviso


def test_malha_grande_demais_e_recusada_antes_de_gastar_chamadas_de_elevacao():
    rs._cache.clear()
    g = nx.MultiDiGraph()
    g.graph["sintetico"] = False
    for i in range(20):
        g.add_node(i, y=-23.62 + i * 1e-4, x=-45.41)

    def elevacao_proibida(coords):
        raise AssertionError("a elevacao NAO deveria ser consultada para uma malha acima do teto")

    limiares = rr.LimiaresIsolamento(max_nos_analise=10)
    with patch.object(rs, "construir_grafo_viario", lambda *a, **k: g), patch.object(rr, "buscar_elevacoes", elevacao_proibida):
        analise = rs.analisar_ponto(REGIAO, _trajetoria(), limiares=limiares)
    assert "20 nos (limite 10)" in analise.aviso and "AIGIS_RAIO_BUSCA_KM" in analise.aviso
    assert analise.isolamento is None


def test_raio_vem_do_ambiente_e_o_parametro_explicito_prevalece():
    rs._cache.clear()
    vistos = []

    def espiao(region, limiares=None, permitir_fallback=True):
        vistos.append(limiares.raio_busca_km)
        raise rr.RedeViariaIndisponivel("parar aqui")

    with patch.object(rs, "construir_grafo_viario", espiao):
        with patch.dict(os.environ, {"AIGIS_RAIO_BUSCA_KM": "1.0"}):
            rs.analisar_ponto(REGIAO, _trajetoria())
            rs.analisar_ponto(REGIAO, _trajetoria(), limiares=rr.LimiaresIsolamento(raio_busca_km=2.5))
    assert vistos == [1.0, 2.5]
