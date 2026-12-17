"""
Testes unitarios do modulo de resiliencia de rotas (aigis/route_resilience.py).

Usa grafos sinteticos e elevacoes simuladas (via monkeypatch de
buscar_elevacoes) — nenhum teste aqui depende de rede ou de OSMnx. Os
testes de grafo exercitam o networkx de verdade (nao um stub), entao
validam o algoritmo em si, nao so a sintaxe.
"""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import networkx as nx  # noqa: E402

from aigis.aggregator import agregar_riscos  # noqa: E402
from aigis.config import Region  # noqa: E402
from aigis.risk_models import RiskScore, calcular_risco_enchente  # noqa: E402
import aigis.route_resilience as rr  # noqa: E402


def test_construir_grafo_viario_cai_para_sintetico_sem_osmnx():
    regiao = Region(id="teste", nome="Regiao Teste", latitude=-23.5505, longitude=-46.6333)
    grafo = rr.construir_grafo_viario(regiao)
    # Sem osmnx instalado neste ambiente de teste, o fallback sintetico e esperado.
    assert grafo.graph["sintetico"] is True
    assert grafo.number_of_nodes() > 0
    assert grafo.number_of_edges() > 0


def test_no_mais_proximo_encontra_o_no_central():
    regiao = Region(id="teste", nome="Regiao Teste", latitude=-23.5505, longitude=-46.6333)
    grafo = rr.construir_grafo_viario(regiao)
    no = rr.no_mais_proximo(grafo, regiao.latitude, regiao.longitude)
    assert no == "sint_0_0"


def test_orientacao_bearing_e_cardinal():
    # de (-23.55,-46.63) para (-23.54,-46.63): latitude aumenta, mesma longitude -> rumo norte
    bearing = rr._orientacao_bearing(-23.55, -46.63, -23.54, -46.63)
    assert bearing < 2.0 or bearing > 358.0
    assert rr.orientacao_cardinal(bearing) == "Norte"


def test_anotar_elevacao_e_declividade_calcula_corretamente():
    grafo = nx.MultiDiGraph()
    grafo.add_node("a", y=-23.60, x=-46.70)
    grafo.add_node("b", y=-23.59, x=-46.70)
    grafo.add_edge("a", "b", length=1110)

    def elevacoes_falsas(coords):
        mapa = {(-23.60, -46.70): 500.0, (-23.59, -46.70): 610.0}
        return [mapa.get(c) for c in coords]

    with patch.object(rr, "buscar_elevacoes", elevacoes_falsas):
        grafo = rr.anotar_elevacao_e_declividade(grafo)

    dado = grafo.get_edge_data("a", "b")[0]
    assert abs(dado["declividade_pct"] - 9.9) < 0.2
    assert dado["orientacao_graus"] < 2.0 or dado["orientacao_graus"] > 358.0


def test_aspecto_da_vertente_aponta_para_onde_o_terreno_desce():
    """
    'a' esta ao sul de 'b'. Se 'b' e mais alto, o terreno desce de norte
    para sul -> encosta voltada para o Sul (aspecto ~180). Se 'b' e mais
    baixo, desce para o Norte (aspecto ~0). O mesmo par de nos, com as
    elevacoes invertidas, precisa dar aspectos opostos.
    """
    def montar(elev_a, elev_b):
        grafo = nx.MultiDiGraph()
        grafo.add_node("a", y=-23.60, x=-46.70)
        grafo.add_node("b", y=-23.59, x=-46.70)  # ao norte de 'a'
        grafo.add_edge("a", "b", length=1110)

        def elevacoes_falsas(coords):
            mapa = {(-23.60, -46.70): elev_a, (-23.59, -46.70): elev_b}
            return [mapa.get(c) for c in coords]

        with patch.object(rr, "buscar_elevacoes", elevacoes_falsas):
            rr.anotar_elevacao_e_declividade(grafo)
        return grafo.get_edge_data("a", "b")[0]["aspecto_graus"]

    aspecto_sobe_para_norte = montar(500.0, 610.0)  # 'b' (norte) mais alto -> desce para o sul
    aspecto_desce_para_norte = montar(610.0, 500.0)  # 'b' (norte) mais baixo -> desce para o norte
    assert rr.orientacao_cardinal(aspecto_sobe_para_norte) == "Sul"
    assert rr.orientacao_cardinal(aspecto_desce_para_norte) == "Norte"


def test_classificar_arestas_em_risco_so_marca_declive_alto_com_escore_critico():
    grafo = nx.MultiDiGraph()
    grafo.add_node("a", y=0, x=0)
    grafo.add_node("b", y=0, x=0)
    grafo.add_edge("a", "b", length=100, declividade_pct=30.0)  # declive alto

    escores_calmos = [RiskScore("enchente", 10.0, True, "", {}), RiskScore("tempestade", 10.0, True, "", {})]
    avaliacao_calma = agregar_riscos("r", "Regiao", escores_calmos)
    grafo_calmo = rr.classificar_arestas_em_risco(grafo.copy(), avaliacao_calma)
    assert grafo_calmo.get_edge_data("a", "b")[0]["em_risco"] is False

    escores_criticos = [RiskScore("enchente", 90.0, True, "", {}), RiskScore("tempestade", 10.0, True, "", {})]
    avaliacao_critica = agregar_riscos("r", "Regiao", escores_criticos)
    grafo_critico = rr.classificar_arestas_em_risco(grafo.copy(), avaliacao_critica)
    assert grafo_critico.get_edge_data("a", "b")[0]["em_risco"] is True
    # Via de declive alto + chuva critica = escorregamento. O rotulo antigo ("enchente") sugeria
    # uma analise de enchente que nao existia; alagamento e tratado a parte (tests/test_alagamento.py).
    assert grafo_critico.get_edge_data("a", "b")[0]["motivo_risco"] == "deslizamento"


def test_declive_baixo_nunca_e_marcado_em_risco_mesmo_com_escore_critico():
    grafo = nx.MultiDiGraph()
    grafo.add_node("a", y=0, x=0)
    grafo.add_node("b", y=0, x=0)
    grafo.add_edge("a", "b", length=100, declividade_pct=2.0)  # declive baixo (via plana)

    escores_criticos = [RiskScore("enchente", 95.0, True, "", {}), RiskScore("tempestade", 95.0, True, "", {})]
    avaliacao_critica = agregar_riscos("r", "Regiao", escores_criticos)
    grafo_critico = rr.classificar_arestas_em_risco(grafo, avaliacao_critica)
    assert grafo_critico.get_edge_data("a", "b")[0]["em_risco"] is False


def test_calcular_tempo_para_isolamento_cenario_tempestade_chegando():
    """
    Cenario deliberado: origem -> meio (via de encosta, declive alto) ->
    abrigo (via segura). A tempestade fica critica a partir de +24h; o
    isolamento so deve ocorrer a partir desse horizonte, nunca antes.
    """
    grafo = nx.MultiDiGraph()
    grafo.graph["sintetico"] = True
    grafo.add_node("origem", y=-23.60, x=-46.70)
    grafo.add_node("meio", y=-23.58, x=-46.68)
    grafo.add_node("abrigo", y=-23.55, x=-46.63)
    grafo.add_edge("origem", "meio", length=500, name="Rua da Encosta", declividade_pct=30.0)
    grafo.add_edge("meio", "origem", length=500, name="Rua da Encosta", declividade_pct=30.0)
    grafo.add_edge("meio", "abrigo", length=800, name="Avenida Segura", declividade_pct=3.0)
    grafo.add_edge("abrigo", "meio", length=800, name="Avenida Segura", declividade_pct=3.0)

    def montar_avaliacao(escore_tempestade):
        escores = [
            calcular_risco_enchente(10.0, 0.1, 0.1, 0.1, 10.0),
            RiskScore("tempestade", escore_tempestade, True, "teste", {}),
        ]
        return agregar_riscos("teste_isolamento", "Regiao Teste", escores)

    trajetoria = {
        0: montar_avaliacao(20.0),
        12: montar_avaliacao(25.0),
        24: montar_avaliacao(75.0),
        48: montar_avaliacao(80.0),
        72: montar_avaliacao(60.0),
    }

    resultado = rr.calcular_tempo_para_isolamento(grafo, "origem", ["abrigo"], trajetoria)
    assert resultado.detalhes_por_horizonte[0] is False
    assert resultado.detalhes_por_horizonte[12] is False
    assert resultado.detalhes_por_horizonte[24] is True
    assert resultado.horizonte_isolamento_horas == 24
    assert resultado.nome_primeira_via_segura == "Rua da Encosta"
    assert resultado.usando_grafo_sintetico is True


def test_calcular_tempo_para_isolamento_sem_rota_alternativa_nunca_isola():
    """Quando nao ha nenhuma via de declive perigoso no caminho, a regiao nunca isola, mesmo com tempestade critica o tempo todo."""
    grafo = nx.MultiDiGraph()
    grafo.add_node("origem", y=0, x=0)
    grafo.add_node("abrigo", y=0, x=0)
    grafo.add_edge("origem", "abrigo", length=500, name="Via Plana", declividade_pct=1.0)
    grafo.add_edge("abrigo", "origem", length=500, name="Via Plana", declividade_pct=1.0)

    def montar_avaliacao_critica():
        escores = [RiskScore("enchente", 95.0, True, "", {}), RiskScore("tempestade", 95.0, True, "", {})]
        return agregar_riscos("r", "Regiao", escores)

    trajetoria = {h: montar_avaliacao_critica() for h in (0, 12, 24, 48, 72)}
    resultado = rr.calcular_tempo_para_isolamento(grafo, "origem", ["abrigo"], trajetoria)
    assert resultado.horizonte_isolamento_horas is None
    assert all(v is False for v in resultado.detalhes_por_horizonte.values())
