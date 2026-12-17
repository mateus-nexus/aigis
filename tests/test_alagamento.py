"""
Testes da analise de alagamento (aigis/route_resilience.py): cota acima da
drenagem (HAND), fundo de vale, proximidade de corpos hidricos e o efeito
disso no Time-to-Isolation.

O teste central e `test_regressao_via_plana_em_baixada_nao_e_declarada_livre`:
reproduz o defeito que motivou esta analise. A versao anterior so marcava
vias de declividade alta, entao uma rua PLANA em baixada, junto a um rio, era
declarada "nunca isola" — uma falsa seguranca.

Sem rede e sem OSMnx: o relevo e os corpos hidricos sao definidos a mao, e o
OSMnx e substituido por falsos que imitam a interface usada.
"""

import math
import os
import random
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import networkx as nx  # noqa: E402

import aigis.route_resilience as rr  # noqa: E402
from aigis.aggregator import agregar_riscos  # noqa: E402
from aigis.config import Region  # noqa: E402
from aigis.geo_utils import distancia_haversine_km  # noqa: E402
from aigis.risk_models import RiskScore  # noqa: E402


def _grafo(nos, arestas=()):
    g = nx.MultiDiGraph()
    g.graph["sintetico"] = False
    for nome, (lat, lon, elev) in nos.items():
        g.add_node(nome, y=lat, x=lon, elevacao_m=elev)
    for u, v, comprimento, nome, declive in arestas:
        g.add_edge(u, v, length=comprimento, name=nome, declividade_pct=declive)
        g.add_edge(v, u, length=comprimento, name=nome, declividade_pct=declive)
    return g


def _avaliacao(enchente=10.0, tempestade=10.0):
    return agregar_riscos("r", "Regiao", [RiskScore("enchente", enchente, True, "", {}), RiskScore("tempestade", tempestade, True, "", {})])


def _rio(lat=-23.5000, lon_a=-46.6010, lon_b=-46.5990, cota=100.0):
    linha = rr.amostrar_polilinha([(lat, lon_a), (lat, lon_b)], 20.0)
    return [{"lat": la, "lon": lo, "elevacao_m": cota} for la, lo in linha]


# ------------------------------------------------------------------ HAND
def test_hand_marca_baixada_junto_ao_rio_mas_nao_a_encosta_alta_junto_ao_mesmo_rio():
    grafo = _grafo({
        "baixada": (-23.5009, -46.6000, 103.0),   # ~99 m do rio, 3 m acima dele
        "encosta": (-23.4991, -46.6000, 125.0),   # ~99 m do rio, 25 m acima dele
        "longe":   (-23.5030, -46.6000, 101.0),   # ~332 m do rio: fora do raio de 250 m
    })
    rr.anotar_suscetibilidade_alagamento(grafo, _rio())
    baixada, encosta, longe = (grafo.nodes[n] for n in ("baixada", "encosta", "longe"))

    assert baixada["suscetivel_alagamento"] is True
    assert baixada["motivos_alagamento"] == ["proximidade_agua_cota_baixa"]
    assert baixada["hand_m"] == 3.0
    assert 90 <= baixada["dist_agua_m"] <= 110

    # Proximidade sozinha nao basta: mesma distancia, mas 25 m acima da drenagem.
    assert encosta["suscetivel_alagamento"] is False
    assert encosta["hand_m"] == 25.0
    # Baixo, porem fora do raio de influencia da agua:
    assert longe["suscetivel_alagamento"] is False and longe["dist_agua_m"] is None


# ------------------------------------------------------------------ fundo de vale
def _anel(centro_elev, anel_elev, n=6, raio_graus=0.0015):
    """Um no central e `n` nos em anel (~165 m), sem nenhum corpo hidrico."""
    lat0, lon0 = -23.5, -46.6
    nos = {"centro": (lat0, lon0, centro_elev)}
    for i in range(n):
        ang = 2 * math.pi * i / n
        nos[f"a{i}"] = (lat0 + raio_graus * math.sin(ang), lon0 + raio_graus * math.cos(ang) / math.cos(math.radians(23.5)), anel_elev)
    return _grafo(nos)


def test_fundo_de_vale_e_detectado_sem_nenhum_dado_de_agua():
    grafo = _anel(centro_elev=90.0, anel_elev=100.0)
    rr.anotar_suscetibilidade_alagamento(grafo, None)  # None = corpos hidricos nao consultados
    centro = grafo.nodes["centro"]
    assert centro["suscetivel_alagamento"] is True
    assert centro["motivos_alagamento"] == ["fundo_de_vale"]
    assert centro["posicao_relativa_m"] == -10.0
    # O anel esta acima do centro: nenhum deles e fundo de vale.
    assert not any(grafo.nodes[f"a{i}"]["suscetivel_alagamento"] for i in range(6))
    resumo = grafo.graph["alagamento"]
    assert resumo["executada"] is True and resumo["completa"] is False
    assert resumo["agua_consultada"] is False and resumo["vale_avaliado"] is True


def test_sem_vizinhos_suficientes_o_relevo_local_nao_e_chutado():
    grafo = _grafo({"a": (-23.50, -46.60, 90.0), "b": (-23.52, -46.60, 100.0), "c": (-23.54, -46.60, 100.0)})
    rr.anotar_suscetibilidade_alagamento(grafo, None)
    assert grafo.nodes["a"]["posicao_relativa_m"] is None
    assert grafo.nodes["a"]["suscetivel_alagamento"] is False
    resumo = grafo.graph["alagamento"]
    assert resumo["vale_avaliado"] is False
    assert resumo["executada"] is False, "nada foi avaliado: nao pode haver nenhuma afirmacao sobre alagamento"


def test_agua_nao_consultada_nao_e_o_mesmo_que_sem_agua():
    base = {"n": (-23.5, -46.6, 100.0)}
    casos = {
        "nao_consultada": (None, False),          # "nao sei": NAO conta como avaliada
        "consultada_sem_agua": ([], True),        # sabemos que nao ha agua no raio
        "agua_sem_cota": ([{"lat": -23.5, "lon": -46.6, "elevacao_m": None}], False),  # HAND nao calculavel
        "agua_com_cota": ([{"lat": -23.5, "lon": -46.6, "elevacao_m": 90.0}], True),
    }
    for nome, (pontos, esperado) in casos.items():
        g = _grafo(base)
        rr.anotar_suscetibilidade_alagamento(g, pontos)
        assert g.graph["alagamento"]["agua_avaliada"] is esperado, nome


# ------------------------------------------------------------------ ativacao por horizonte
def _aresta_alagavel(declive):
    g = nx.MultiDiGraph()
    g.add_node("a", y=0, x=0)
    g.add_node("b", y=0, x=0)
    g.add_edge("a", "b", length=100, declividade_pct=declive, suscetivel_alagamento=True)
    return g


def test_alagamento_so_ativa_com_enchente_vento_nao_alaga_rua():
    so_vento = rr.classificar_arestas_em_risco(_aresta_alagavel(1.0), _avaliacao(enchente=10.0, tempestade=95.0))
    assert so_vento.get_edge_data("a", "b")[0]["em_risco"] is False
    abaixo_do_limiar = rr.classificar_arestas_em_risco(_aresta_alagavel(1.0), _avaliacao(enchente=45.0))
    assert abaixo_do_limiar.get_edge_data("a", "b")[0]["em_risco"] is False
    chuva = rr.classificar_arestas_em_risco(_aresta_alagavel(1.0), _avaliacao(enchente=90.0))
    dado = chuva.get_edge_data("a", "b")[0]
    assert dado["em_risco"] is True and dado["motivos_risco"] == ["alagamento"]


def test_motivos_de_declive_distinguem_chuva_de_vento():
    def com_declive(**kw):
        g = nx.MultiDiGraph()
        g.add_node("a", y=0, x=0)
        g.add_node("b", y=0, x=0)
        g.add_edge("a", "b", length=100, declividade_pct=40.0)
        return rr.classificar_arestas_em_risco(g, _avaliacao(**kw)).get_edge_data("a", "b")[0]["motivos_risco"]
    assert com_declive(enchente=90.0) == ["deslizamento"]
    assert com_declive(enchente=10.0, tempestade=95.0) == ["tempestade"]
    assert com_declive(enchente=10.0, tempestade=10.0) == []


# ------------------------------------------------------------------ Time-to-Isolation
def test_regressao_via_plana_em_baixada_nao_e_declarada_livre():
    """
    O defeito que motivou a analise: origem -> vila -> abrigo, TUDO plano (1%).
    A vila fica 2 m acima de um rio. Com enchente critica a partir de +24h, a
    versao anterior (so declividade) concluia "nunca isola". Agora a vila e
    reconhecida como baixada e o corte aparece.
    """
    nos = {
        "origem": (-23.5600, -46.6500, 110.0),
        "vila":   (-23.5505, -46.6500, 102.0),
        "abrigo": (-23.5400, -46.6500, 140.0),
    }
    arestas = [("origem", "vila", 1000, "Rua Plana A", 1.0), ("vila", "abrigo", 1000, "Rua Plana B", 1.0)]
    rio = [{"lat": -23.5500, "lon": -46.6500, "elevacao_m": 100.0}]
    trajetoria = {0: _avaliacao(enchente=10.0), 12: _avaliacao(enchente=20.0), 24: _avaliacao(enchente=90.0), 48: _avaliacao(enchente=90.0)}

    sem_analise = _grafo(nos, arestas)  # comportamento da versao anterior: nenhuma marca de alagamento
    anterior = rr.calcular_tempo_para_isolamento(sem_analise, "origem", ["abrigo"], trajetoria)
    assert anterior.horizonte_isolamento_horas is None, "documenta o defeito: via plana nunca era cortada"

    com_analise = _grafo(nos, arestas)
    rr.anotar_suscetibilidade_alagamento(com_analise, rio)
    atual = rr.calcular_tempo_para_isolamento(com_analise, "origem", ["abrigo"], trajetoria)
    assert atual.horizonte_isolamento_horas == 24
    assert atual.motivos_isolamento == ["alagamento"]
    assert atual.analise_alagamento["executada"] is True


def test_causa_do_isolamento_so_lista_o_que_e_individualmente_suficiente():
    """
    Duas rotas paralelas: uma por via ingreme (deslizamento), outra por via
    baixa (alagamento). Nenhuma sozinha isola; juntas, sim. Ambas sao causas.
    """
    g = nx.MultiDiGraph()
    g.graph["sintetico"] = False
    for n in ("origem", "ingreme", "baixa", "abrigo"):
        g.add_node(n, y=0, x=0)
    for u, v, declive, alagavel in (("origem", "ingreme", 40.0, False), ("ingreme", "abrigo", 40.0, False),
                                    ("origem", "baixa", 1.0, True), ("baixa", "abrigo", 1.0, True)):
        g.add_edge(u, v, length=100, name=f"{u}-{v}", declividade_pct=declive, suscetivel_alagamento=alagavel)
    traj = {0: _avaliacao(enchente=10.0), 24: _avaliacao(enchente=90.0)}
    r = rr.calcular_tempo_para_isolamento(g, "origem", ["abrigo"], traj)
    assert r.horizonte_isolamento_horas == 24
    assert r.motivos_isolamento == ["alagamento", "deslizamento"]

    # Se so a rota alagavel existir, so o alagamento e causa suficiente.
    g2 = nx.MultiDiGraph()
    g2.graph["sintetico"] = False
    for n in ("origem", "baixa", "abrigo"):
        g2.add_node(n, y=0, x=0)
    for u, v in (("origem", "baixa"), ("baixa", "abrigo")):
        g2.add_edge(u, v, length=100, declividade_pct=1.0, suscetivel_alagamento=True)
    r2 = rr.calcular_tempo_para_isolamento(g2, "origem", ["abrigo"], traj)
    assert r2.motivos_isolamento == ["alagamento"]


def test_malha_desconexa_nao_vira_alarme_de_isolamento():
    """Sem caminho ate a zona segura NEM SEM risco (ex.: rua de mao unica): defeito da malha, nao achado de risco."""
    g = nx.MultiDiGraph()
    g.graph["sintetico"] = False
    g.add_node("origem", y=0, x=0)
    g.add_node("abrigo", y=0, x=0)
    g.add_edge("abrigo", "origem", length=100, declividade_pct=1.0)  # so existe o sentido abrigo -> origem
    traj = {0: _avaliacao(enchente=95.0), 24: _avaliacao(enchente=95.0)}
    r = rr.calcular_tempo_para_isolamento(g, "origem", ["abrigo"], traj)
    assert r.malha_desconexa is True
    assert r.horizonte_isolamento_horas is None, "nao se manda evacuar por causa de um artefato da malha"
    assert r.motivos_isolamento == []


def test_resultado_informa_se_a_origem_esta_em_zona_alagavel():
    grafo = _grafo({"origem": (-23.5009, -46.6000, 103.0), "abrigo": (-23.4900, -46.6000, 150.0)},
                   [("origem", "abrigo", 1200, "Via", 1.0)])
    rr.anotar_suscetibilidade_alagamento(grafo, _rio())
    r = rr.calcular_tempo_para_isolamento(grafo, "origem", ["abrigo"], {0: _avaliacao(enchente=10.0)})
    assert r.origem_em_zona_alagavel is True
    assert r.to_dict()["origem_em_zona_alagavel"] is True
    assert "analise_alagamento" in r.to_dict() and "motivos_isolamento" in r.to_dict()


# ------------------------------------------------------------------ geometria e busca de agua
def test_distancia_plana_confere_com_haversine():
    for (la1, lo1, la2, lo2) in ((-23.5, -46.6, -23.5045, -46.6000), (-23.5, -46.6, -23.52, -46.58), (-20.8, -49.38, -20.81, -49.37)):
        plana = rr._distancia_plana_m(la1, lo1, la2, lo2)
        esfera = distancia_haversine_km(la1, lo1, la2, lo2) * 1000.0
        assert abs(plana - esfera) / esfera < 0.01


def test_grade_espacial_equivale_a_busca_por_forca_bruta():
    rng = random.Random(42)
    pontos = [(-23.5 + rng.uniform(-0.01, 0.01), -46.6 + rng.uniform(-0.01, 0.01), i) for i in range(400)]
    grade = rr._GradeEspacial(pontos, 0.0015)
    for _ in range(25):
        lat, lon = -23.5 + rng.uniform(-0.008, 0.008), -46.6 + rng.uniform(-0.008, 0.008)
        esperado = {c for la, lo, c in pontos if rr._distancia_plana_m(lat, lon, la, lo) <= 250.0}
        obtido = {c for (_d, _la, _lo, c) in grade.proximos(lat, lon, 250.0)}
        assert obtido == esperado


def test_amostrar_polilinha_adensa_e_preserva_extremos():
    linha = [(-23.5000, -46.6000), (-23.5009, -46.6000)]  # ~99 m
    pontos = rr.amostrar_polilinha(linha, 40.0)
    assert pontos[0] == linha[0] and pontos[-1] == linha[-1]
    assert len(pontos) == 4  # origem + ceil(99/40)=3 passos
    for a, b in zip(pontos, pontos[1:]):
        assert rr._distancia_plana_m(*a, *b) <= 40.0 + 1e-6
    assert rr.amostrar_polilinha([], 40.0) == []


class _Linha:
    geom_type = "LineString"
    is_empty = False
    def __init__(self, coords_xy): self.coords = coords_xy


class _Poligono:
    geom_type = "Polygon"
    is_empty = False
    def __init__(self, coords_xy):
        self.exterior = type("E", (), {"coords": coords_xy})()


class _Multi:
    geom_type = "MultiLineString"
    is_empty = False
    def __init__(self, geoms): self.geoms = geoms


def test_coordenadas_da_geometria_inverte_xy_para_lat_lon_sem_precisar_de_shapely():
    # shapely guarda (x=lon, y=lat); o modulo trabalha em (lat, lon)
    assert rr.coordenadas_da_geometria(_Linha([(-46.6, -23.5), (-46.59, -23.51)])) == [[(-23.5, -46.6), (-23.51, -46.59)]]
    assert rr.coordenadas_da_geometria(_Poligono([(-46.6, -23.5, 10.0), (-46.5, -23.4, 10.0)])) == [[(-23.5, -46.6), (-23.4, -46.5)]]
    multi = _Multi([_Linha([(-46.6, -23.5)]), _Linha([(-46.7, -23.6)])])
    assert rr.coordenadas_da_geometria(multi) == [[(-23.5, -46.6)], [(-23.6, -46.7)]]
    assert rr.coordenadas_da_geometria(object()) == []


def test_afinar_limita_a_quantidade_de_pontos():
    pontos = [(float(i), 0.0) for i in range(1000)]
    assert len(rr._afinar(pontos, 300)) <= 300
    assert rr._afinar(pontos, 5000) == pontos


REGIAO = Region(id="r", nome="Regiao", latitude=-23.5, longitude=-46.6)


def test_buscar_pontos_agua_sem_osmnx_devolve_none_e_nao_lista_vazia():
    # None = "nao sei"; [] = "consultei e nao ha agua". Confundir os dois e a falsa seguranca.
    with patch.object(rr, "OSMNX_DISPONIVEL", False):
        assert rr.buscar_pontos_agua(REGIAO) is None


class _OxFalso:
    def __init__(self, resultado=None, erro=None):
        self.resultado, self.erro = resultado, erro
    def features_from_point(self, *a, **k):
        if self.erro:
            raise self.erro
        return self.resultado


class _Feicoes:
    def __init__(self, geoms): self.geometry, self.empty = geoms, not geoms


class InsufficientResponseError(Exception):
    """Mesmo nome da excecao do OSMnx para 'nenhuma feicao encontrada'."""


def test_buscar_pontos_agua_distingue_sem_agua_de_falha_de_consulta():
    with patch.object(rr, "OSMNX_DISPONIVEL", True):
        with patch.object(rr, "ox", _OxFalso(erro=InsufficientResponseError("sem feicoes"))):
            assert rr.buscar_pontos_agua(REGIAO) == [], "consulta ok sem agua mapeada"
        with patch.object(rr, "ox", _OxFalso(resultado=_Feicoes([]))):
            assert rr.buscar_pontos_agua(REGIAO) == [], "resposta vazia tambem e 'sem agua'"
        with patch.object(rr, "ox", _OxFalso(erro=RuntimeError("Overpass fora do ar"))):
            assert rr.buscar_pontos_agua(REGIAO) is None, "falha de rede e 'nao sei', nunca 'sem agua'"


def test_buscar_pontos_agua_amostra_o_rio_e_anexa_a_cota():
    rio = _Linha([(-46.6010, -23.5000), (-46.5990, -23.5000)])  # ~204 m
    with patch.object(rr, "OSMNX_DISPONIVEL", True), patch.object(rr, "ox", _OxFalso(resultado=_Feicoes([rio]))), \
         patch.object(rr, "buscar_elevacoes", lambda pts: [100.0 + i for i, _ in enumerate(pts)]):
        pontos = rr.buscar_pontos_agua(REGIAO)
    assert len(pontos) >= 5
    assert all(set(p) == {"lat", "lon", "elevacao_m"} for p in pontos)
    assert pontos[0]["elevacao_m"] == 100.0 and pontos[1]["elevacao_m"] == 101.0
    assert all(abs(p["lat"] - (-23.5)) < 1e-9 for p in pontos)


def test_distancia_minima_agua_nao_inventa_distancia_sem_dado():
    assert rr.distancia_minima_agua_m(-23.5, -46.6, None) is None
    assert rr.distancia_minima_agua_m(-23.5, -46.6, []) is None
    d = rr.distancia_minima_agua_m(-23.5009, -46.6000, _rio())
    assert 90 <= d <= 110
