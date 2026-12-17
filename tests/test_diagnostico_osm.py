"""
Ferramenta de diagnostico com dados reais (aigis/diagnostico_osm.py).

O OSM real nunca e exercitado aqui (sem rede, sem osmnx). Testa-se a LOGICA do
diagnostico: o que conta como PASS/AVISO/FALHA, que a falha e clara e acionavel,
e que o fluxo completo funciona com um OSM simulado.
"""

import io
import os
import sys
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import networkx as nx  # noqa: E402

import aigis.diagnostico_osm as d  # noqa: E402
import aigis.resilience_service as rs  # noqa: E402
import aigis.route_resilience as rr  # noqa: E402


def _perfeito():
    return {
        "osmnx_instalado": True, "chuva_simulada": True,
        "malha": {"ok": True, "erro": None, "fonte": "osmnx", "nos": 900, "arestas": 2100, "pct_com_nome": 82.0, "segundos": 14.2},
        "elevacao": {"cobertura_pct": 99.0}, "agua": {"consultada": True, "pontos": 120},
        "alagamento": {"executada": True, "completa": True, "nos_suscetiveis": 31},
        "pipeline": {"ok": True, "aviso": None},
    }


def _status(r):
    return {v.nome: v for v in d.avaliar_verificacoes(r)}


def test_cenario_perfeito_passa_em_tudo():
    vs = d.avaliar_verificacoes(_perfeito())
    assert all(v.status == "PASS" for v in vs), [(v.nome, v.status) for v in vs]


def test_sem_osmnx_falha_cedo_com_dica_de_instalacao():
    vs = d.avaliar_verificacoes({"osmnx_instalado": False})
    assert len(vs) == 1 and vs[0].status == "FALHA" and "requirements-optional.txt" in vs[0].dica


def test_malha_real_indisponivel_falha_e_pula_o_resto_sem_mascarar():
    r = _perfeito()
    r["malha"] = {"ok": False, "erro": "Malha viaria real exigida, mas indisponivel: OSMnx falhou: timeout"}
    s = _status(r)
    assert s["Malha viaria REAL do OpenStreetMap"].status == "FALHA"
    assert "timeout" in s["Malha viaria REAL do OpenStreetMap"].detalhe and "Overpass" in s["Malha viaria REAL do OpenStreetMap"].dica
    for nome in ("Elevacao (Open-Meteo)", "Corpos hidricos consultados", "Alagamento avaliado", "Pipeline completo"):
        assert s[nome].status == "PULADO"


def test_limiares_de_elevacao_e_de_alagamento():
    r = _perfeito(); r["elevacao"] = {"cobertura_pct": 70.0}
    assert _status(r)["Elevacao (Open-Meteo)"].status == "AVISO"
    r["elevacao"] = {"cobertura_pct": 20.0}
    assert _status(r)["Elevacao (Open-Meteo)"].status == "FALHA"

    r = _perfeito(); r["agua"] = {"consultada": False, "pontos": None}
    assert _status(r)["Corpos hidricos consultados"].status == "FALHA"
    r["agua"] = {"consultada": True, "pontos": 0}  # consulta ok, sem agua mapeada: e dado valido
    assert _status(r)["Corpos hidricos consultados"].status == "PASS"

    r = _perfeito(); r["alagamento"] = {"executada": True, "completa": False, "nos_suscetiveis": 2}
    assert _status(r)["Alagamento avaliado"].status == "AVISO"
    r["alagamento"] = {"executada": False, "completa": False}
    assert _status(r)["Alagamento avaliado"].status == "FALHA"

    r = _perfeito(); r["malha"]["pct_com_nome"] = 10.0
    assert _status(r)["Nomes de via reais"].status == "AVISO"
    assert _status(r)["Nomes de via reais"].critica is False


def _rodar(args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        codigo = d.main(args)
    return codigo, buf.getvalue()


def test_regiao_inexistente_ou_sem_argumentos_retornam_1_e_listam_as_opcoes():
    codigo, saida = _rodar(["regiao_que_nao_existe"])
    assert codigo == 1 and "caraguatatuba_br" in saida and "sao_paulo_br" in saida
    assert _rodar([])[0] == 1


def test_sem_osmnx_retorna_2_e_a_mensagem_e_acionavel():
    with patch.object(rr, "OSMNX_DISPONIVEL", False):
        codigo, saida = _rodar(["caraguatatuba_br"])
    assert codigo == 2
    assert "requirements-optional.txt" in saida and "RESULTADO" in saida


def _grafo_baixada():
    g = nx.MultiDiGraph()
    g.graph["sintetico"] = False
    g.graph["fonte"] = "osmnx"
    for n, (la, lo) in {"origem": (-23.5600, -46.65), "vila": (-23.5505, -46.65), "abrigo": (-23.5400, -46.65)}.items():
        g.add_node(n, y=la, x=lo)
    for u, v, nome in (("origem", "vila", "Rua Plana A"), ("vila", "abrigo", "Rua Plana B")):
        g.add_edge(u, v, length=1000, name=nome)
        g.add_edge(v, u, length=1000, name=nome)
    return g


_ELEV = {(-23.5600, -46.65): 110.0, (-23.5505, -46.65): 102.0, (-23.5400, -46.65): 140.0}
_RIO = [{"lat": -23.5500, "lon": -46.65, "elevacao_m": 100.0}]


def test_fluxo_completo_com_osm_simulado_passa_e_avisa_que_a_chuva_e_simulada():
    rs._cache.clear()
    with patch.object(rr, "OSMNX_DISPONIVEL", True), patch.object(rs, "construir_grafo_viario", lambda *a, **k: _grafo_baixada()), \
         patch.object(rr, "buscar_elevacoes", lambda cs: [_ELEV.get(c) for c in cs]), patch.object(rs, "buscar_pontos_agua", lambda *a, **k: _RIO):
        codigo, saida = _rodar(["--lat", "-23.56", "--lon", "-46.65", "--nome", "Teste"])
    assert codigo == 0, saida
    assert "[PASS  ] Malha viaria REAL do OpenStreetMap" in saida
    assert "Corte da rota: em ate +12h (causa: alagamento)" in saida
    assert "ATENCAO: a chuva foi simulada" in saida and "NAO e uma previsao real" in saida
    assert "[AVISO ] Alagamento avaliado" in saida  # 3 nos nao permitem detectar fundo de vale: parcial, e o relatorio diz
    assert "SMS: [A.I.GIS]" in saida


def test_falha_do_osm_gera_relatorio_de_falha_com_dica_e_codigo_1():
    rs._cache.clear()

    def quebra(*a, **k):
        raise rr.RedeViariaIndisponivel("Malha viaria real exigida, mas indisponivel: OSMnx falhou: timeout")

    with patch.object(rr, "OSMNX_DISPONIVEL", True), patch.object(rs, "construir_grafo_viario", quebra):
        codigo, saida = _rodar(["--lat", "-23.56", "--lon", "-46.65"])
    assert codigo == 1
    assert "[FALHA ] Malha viaria REAL do OpenStreetMap" in saida and "timeout" in saida
    assert "[PULADO]" in saida and "Overpass" in saida
