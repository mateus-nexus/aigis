"""
Testes da camada de servico de resiliencia (aigis/resilience_service.py).

Cobrem as duas protecoes contra falha silenciosa (cobertura de elevacao e
cache so de dado valido) e um cenario ponta a ponta com malha "real"
simulada (grafo com sintetico=False, nome de via e relevo definidos).
Sem rede: elevacoes e construcao de malha sao substituidas por falsos.
"""

import os
import re
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import networkx as nx  # noqa: E402

import aigis.resilience_service as rs  # noqa: E402
import aigis.route_resilience as rr  # noqa: E402
from aigis.aggregator import agregar_riscos  # noqa: E402
from aigis.config import Region  # noqa: E402
from aigis.risk_models import RiskScore, calcular_risco_enchente  # noqa: E402

REGIAO = Region(id="fim_a_fim", nome="Bairro Teste, Sao Paulo", latitude=-23.60, longitude=-46.70)


def _trajetoria_critica_a_partir_de_24h():
    def av(escore_tempestade):
        return agregar_riscos(
            "fim_a_fim", REGIAO.nome,
            [calcular_risco_enchente(10.0, 0.1, 0.1, 0.1, 10.0), RiskScore("tempestade", escore_tempestade, True, "", {})],
        )
    return {0: av(20.0), 12: av(25.0), 24: av(75.0), 48: av(80.0), 72: av(60.0)}


def _grafo_real_simulado():
    """origem -> meio (encosta ingreme, 'Rua da Encosta') -> abrigo (via plana); sintetico=False."""
    g = nx.MultiDiGraph()
    g.graph["sintetico"] = False
    g.graph["fonte"] = "osmnx"
    g.add_node("origem", y=-23.60, x=-46.70)
    g.add_node("meio", y=-23.58, x=-46.68)
    g.add_node("abrigo", y=-23.55, x=-46.63)
    for u, v, comp, nome in (("origem", "meio", 500, "Rua da Encosta"), ("meio", "abrigo", 800, "Avenida Segura")):
        g.add_edge(u, v, length=comp, name=nome)
        g.add_edge(v, u, length=comp, name=nome)
    return g


def _elevacoes_do_cenario(coords):
    mapa = {(-23.60, -46.70): 500.0, (-23.58, -46.68): 700.0, (-23.55, -46.63): 705.0}
    return [mapa.get(c) for c in coords]


def test_elevacao_indisponivel_nao_executa_analise_de_rotas_e_nao_vai_para_o_cache():
    rs._cache.clear()
    chamadas = {"n": 0}

    def construir_contando(region, *a, **k):
        chamadas["n"] += 1
        return _grafo_real_simulado()

    sem_elevacao = lambda coords: [None] * len(coords)  # noqa: E731
    with patch.object(rs, "construir_grafo_viario", construir_contando), patch.object(rr, "buscar_elevacoes", sem_elevacao):
        r1 = rs.analisar_ponto(REGIAO, _trajetoria_critica_a_partir_de_24h())
        r2 = rs.analisar_ponto(REGIAO, _trajetoria_critica_a_partir_de_24h())

    assert r1.isolamento is None, "sem elevacao, 'a rota nunca isola' seria uma garantia falsa"
    assert "Elevacao indisponivel" in r1.aviso
    assert r1.cobertura_declividade_pct == 0.0
    assert chamadas["n"] == 2, "falha de elevacao nao pode ficar presa no cache por 24h"
    # o alerta de risco geral ainda sai (a trajetoria e critica), mas sem frase de rota
    assert r1.alerta is not None
    assert "rota de saida" not in r1.alerta.mensagem_detalhada.lower()


def test_cenario_ponta_a_ponta_com_malha_real_simulada():
    rs._cache.clear()
    with patch.object(rs, "construir_grafo_viario", lambda region, *a, **k: _grafo_real_simulado()), \
         patch.object(rr, "buscar_elevacoes", _elevacoes_do_cenario):
        analise = rs.analisar_ponto(REGIAO, _trajetoria_critica_a_partir_de_24h())

    # Sem OSMnx nao ha corpos hidricos, e a malha de 3 nos nao permite detectar fundo de vale:
    # o alagamento NAO foi avaliado, e o resultado precisa dizer isso em vez de calar.
    assert "Alagamento nao avaliado" in analise.aviso
    assert analise.alagamento["executada"] is False
    assert analise.cobertura_declividade_pct == 100.0
    assert analise.fonte_malha == "osmnx"
    assert analise.isolamento.horizonte_isolamento_horas == 24
    assert analise.isolamento_horas_confiavel == 24

    texto = analise.alerta.mensagem_detalhada
    assert re.search(r"Encosta de 22 graus", texto)  # atan(200m/500m = 40%) = 21.8 graus
    assert "Rua da Encosta" in texto
    assert "+24h" in texto
    # O cenario dispara por tempestade (enchente baixa) numa via ingreme: a causa e vento, nao chuva.
    assert "(queda de arvores e postes)" in texto
    assert analise.isolamento.motivos_isolamento == ["tempestade"]
    assert analise.alerta.nivel_operacional in ("LARANJA", "VERMELHO")


def test_malha_sintetica_nao_expoe_horizonte_de_isolamento_como_confiavel():
    rs._cache.clear()
    plano = lambda coords: [500.0] * len(coords)  # noqa: E731  relevo plano: sem arestas em risco
    with patch.object(rr, "buscar_elevacoes", plano):
        analise = rs.analisar_ponto(REGIAO, _trajetoria_critica_a_partir_de_24h())
    assert analise.fonte_malha == "grade_sintetica"
    assert analise.isolamento is not None and analise.isolamento.usando_grafo_sintetico is True
    assert analise.isolamento_horas_confiavel is None, "malha sintetica nunca vira dado para o bundle offline"
    assert "cortada" not in analise.alerta.mensagem_detalhada


def test_grafo_com_elevacao_valida_e_reutilizado_do_cache():
    rs._cache.clear()
    chamadas = {"n": 0}

    def construir_contando(region, *a, **k):
        chamadas["n"] += 1
        return _grafo_real_simulado()

    with patch.object(rs, "construir_grafo_viario", construir_contando), patch.object(rr, "buscar_elevacoes", _elevacoes_do_cenario):
        rs.analisar_ponto(REGIAO, _trajetoria_critica_a_partir_de_24h())
        rs.analisar_ponto(REGIAO, _trajetoria_critica_a_partir_de_24h())
    assert chamadas["n"] == 1, "relevo valido deve ser reutilizado: montar a malha custa dezenas de chamadas de rede"


def test_falha_inesperada_vira_aviso_e_nunca_excecao():
    rs._cache.clear()

    def quebra(region, *a, **k):
        raise RuntimeError("Overpass fora do ar")

    with patch.object(rs, "construir_grafo_viario", quebra):
        analise = rs.analisar_ponto(REGIAO, _trajetoria_critica_a_partir_de_24h())
    assert analise.isolamento is None and analise.alerta is None
    assert "Overpass fora do ar" in analise.aviso


def test_abrigos_informados_substituem_a_zona_segura_padrao():
    rs._cache.clear()
    with patch.object(rs, "construir_grafo_viario", lambda region, *a, **k: _grafo_real_simulado()), \
         patch.object(rr, "buscar_elevacoes", _elevacoes_do_cenario):
        analise = rs.analisar_ponto(REGIAO, _trajetoria_critica_a_partir_de_24h(), abrigos=[(-23.55, -46.63)])
    assert analise.isolamento.horizonte_isolamento_horas == 24


# ---------------------------------------------------------------- alagamento ponta a ponta
REGIAO_BAIXADA = Region(id="baixada", nome="Vila da Baixada, Sao Paulo", latitude=-23.56, longitude=-46.65)


def _grafo_baixada():
    """origem -> vila (baixada) -> abrigo, tudo PLANO. A vila fica 2 m acima de um rio."""
    g = nx.MultiDiGraph()
    g.graph["sintetico"] = False
    g.graph["fonte"] = "osmnx"
    g.add_node("origem", y=-23.5600, x=-46.65)
    g.add_node("vila", y=-23.5505, x=-46.65)
    g.add_node("abrigo", y=-23.5400, x=-46.65)
    for u, v, nome in (("origem", "vila", "Rua Plana A"), ("vila", "abrigo", "Rua Plana B")):
        g.add_edge(u, v, length=1000, name=nome)
        g.add_edge(v, u, length=1000, name=nome)
    return g


def _elevacoes_baixada(coords):
    mapa = {(-23.5600, -46.65): 110.0, (-23.5505, -46.65): 102.0, (-23.5400, -46.65): 140.0}
    return [mapa.get(c) for c in coords]


RIO_PERTO_DA_VILA = [{"lat": -23.5500, "lon": -46.65, "elevacao_m": 100.0}]  # ~55 m da vila, 2 m abaixo dela


def _trajetoria_enchente_a_partir_de_24h():
    def av(e):
        return agregar_riscos("baixada", REGIAO_BAIXADA.nome, [RiskScore("enchente", e, True, "", {}), RiskScore("tempestade", 10.0, True, "", {})])
    return {0: av(10.0), 12: av(20.0), 24: av(90.0), 48: av(90.0), 72: av(60.0)}


def test_baixada_plana_junto_ao_rio_e_cortada_por_alagamento_no_pipeline_completo():
    """O defeito original, de ponta a ponta: via plana, declive ~1%, e mesmo assim cortada pela enchente."""
    rs._cache.clear()
    with patch.object(rs, "construir_grafo_viario", lambda r, *a, **k: _grafo_baixada()), \
         patch.object(rr, "buscar_elevacoes", _elevacoes_baixada), \
         patch.object(rs, "buscar_pontos_agua", lambda r, *a, **k: RIO_PERTO_DA_VILA):
        analise = rs.analisar_ponto(REGIAO_BAIXADA, _trajetoria_enchente_a_partir_de_24h())

    assert analise.isolamento.horizonte_isolamento_horas == 24
    assert analise.isolamento.motivos_isolamento == ["alagamento"]
    assert analise.isolamento_horas_confiavel == 24
    texto = analise.alerta.mensagem_detalhada
    assert "deve ser cortada em ate +24h (alagamento)" in texto
    assert "Evacue antes disso" in texto
    # a agua foi avaliada; o fundo de vale nao (so 3 nos): parcial, e o aviso diz exatamente o que faltou
    assert analise.alagamento["agua_avaliada"] is True and analise.alagamento["completa"] is False
    assert "parcialmente" in analise.aviso and "fundos de vale" in analise.aviso


def test_sem_dados_de_agua_a_baixada_nao_vira_rota_livre():
    """
    O caso inverso: a MESMA baixada, mas a consulta de corpos hidricos falhou (None = "nao sei").
    O resultado nao pode soar como "rota livre": tem que dizer que o alagamento nao foi avaliado.
    """
    rs._cache.clear()
    with patch.object(rs, "construir_grafo_viario", lambda r, *a, **k: _grafo_baixada()), \
         patch.object(rr, "buscar_elevacoes", _elevacoes_baixada), \
         patch.object(rs, "buscar_pontos_agua", lambda r, *a, **k: None):
        analise = rs.analisar_ponto(REGIAO_BAIXADA, _trajetoria_enchente_a_partir_de_24h())

    assert analise.isolamento.horizonte_isolamento_horas is None  # sem dado, nao ha corte a mostrar...
    assert analise.alagamento["executada"] is False
    assert "Alagamento nao avaliado" in analise.aviso
    texto = analise.alerta.mensagem_detalhada
    assert "o alagamento da rota de saida nao foi avaliado" in texto  # ...mas a ausencia de corte NAO e apresentada como seguranca
    assert "Nenhum corte" not in texto and "permanece viavel" not in texto
    assert "Alagamento da rota nao avaliado" in analise.alerta.mensagem_sms


def test_resposta_consulta_agua_uma_unica_vez_e_reutiliza_o_cache():
    rs._cache.clear()
    consultas = {"n": 0}

    def agua_contando(region, *a, **k):
        consultas["n"] += 1
        return RIO_PERTO_DA_VILA

    with patch.object(rs, "construir_grafo_viario", lambda r, *a, **k: _grafo_baixada()), \
         patch.object(rr, "buscar_elevacoes", _elevacoes_baixada), patch.object(rs, "buscar_pontos_agua", agua_contando):
        rs.analisar_ponto(REGIAO_BAIXADA, _trajetoria_enchente_a_partir_de_24h())
        rs.analisar_ponto(REGIAO_BAIXADA, _trajetoria_enchente_a_partir_de_24h())
    assert consultas["n"] == 1, "a distancia ao rio sai dos mesmos pontos: nao ha segunda ida ao Overpass"


def test_nao_sei_da_agua_nao_fica_preso_no_cache_por_um_dia():
    """Relevo e estavel (24 h), mas 'consulta de agua falhou' so vale por alguns minutos."""
    def contar(agua, envelhecer_s):
        rs._cache.clear()
        construcoes = {"n": 0}

        def construir(region, *a, **k):
            construcoes["n"] += 1
            return _grafo_baixada()

        with patch.object(rs, "construir_grafo_viario", construir), patch.object(rr, "buscar_elevacoes", _elevacoes_baixada), \
             patch.object(rs, "buscar_pontos_agua", lambda r, *a, **k: agua):
            rs.analisar_ponto(REGIAO_BAIXADA, _trajetoria_enchente_a_partir_de_24h())
            for entrada in rs._cache.values():
                entrada["ts"] -= envelhecer_s  # simula a passagem do tempo
            rs.analisar_ponto(REGIAO_BAIXADA, _trajetoria_enchente_a_partir_de_24h())
        return construcoes["n"]

    onze_minutos = 11 * 60
    assert contar(None, onze_minutos) == 2, "falha da consulta de agua expirou (TTL curto) e a malha foi refeita"
    assert contar(RIO_PERTO_DA_VILA, onze_minutos) == 1, "com agua conhecida, o cache de 24 h continua valendo"
    assert contar([], onze_minutos) == 1, "'consultei e nao ha agua' tambem e dado valido"
