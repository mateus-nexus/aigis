"""
Testes do motor de alerta hiperlocal (aigis/hyperlocal_alert.py).

Cobrem as tres garantias de projeto do modulo: (1) nao inventar dado,
(2) suprimir alerta quando nao ha motivo real (anti-fadiga) e
(3) nunca citar nome de via de uma malha sintetica como se fosse real.
Dados sinteticos, sem rede.
"""

import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import networkx as nx  # noqa: E402

from aigis.aggregator import agregar_riscos  # noqa: E402
from aigis.config import Region  # noqa: E402
from aigis.hyperlocal_alert import (  # noqa: E402
    buscar_distancia_corpo_hidrico_m,
    extrair_terreno_no,
    gerar_alerta_hiperlocal,
    nos_seguros_por_perimetro,
)
from aigis.risk_models import RiskScore, calcular_risco_enchente  # noqa: E402
from aigis.route_resilience import ResultadoIsolamento  # noqa: E402

REGIAO = Region(id="sjrp_teste", nome="Sao Jose do Rio Preto, Sao Paulo", latitude=-20.8081, longitude=-49.3811)


def _avaliacao_calma():
    return agregar_riscos("sjrp_teste", REGIAO.nome, [calcular_risco_enchente(5.0, 0.1, 0.1, 0.1, 5.0)])


def _avaliacao_critica(chuva_mm=180.0):
    return agregar_riscos("sjrp_teste", REGIAO.nome, [calcular_risco_enchente(chuva_mm, 0.42, 0.40, 0.38, 90.0)])


def _trajetoria_critica_em_24h():
    return {0: _avaliacao_calma(), 12: _avaliacao_calma(), 24: _avaliacao_critica(), 48: _avaliacao_critica(), 72: _avaliacao_critica()}


def _isolamento(horizonte=24, via="Rua da Encosta", sintetico=False, motivos=None, alag=None, desconexa=False):
    return ResultadoIsolamento(
        region_id="sjrp_teste", no_origem="o", horizonte_isolamento_horas=horizonte,
        rota_segura_mais_proxima=None, nome_primeira_via_segura=via,
        detalhes_por_horizonte={0: False, 24: horizonte is not None}, usando_grafo_sintetico=sintetico,
        motivos_isolamento=motivos or [], analise_alagamento=alag or {}, malha_desconexa=desconexa,
    )


ALAG_COMPLETO = {"executada": True, "completa": True, "agua_avaliada": True, "vale_avaliado": True}
ALAG_PARCIAL = {"executada": True, "completa": False, "agua_avaliada": False, "vale_avaliado": True}
ALAG_NAO_AVALIADO = {"executada": False, "completa": False}


TERRENO_38_GRAUS_SUL = {
    "declividade_pct": 78.0, "declividade_graus": 38.0, "aspecto_graus": 180.0,
    "aspecto_cardinal": "Sul", "elevacao_m": 520.0,
}


def test_supressao_anti_fadiga_sem_motivo_real_retorna_none():
    trajetoria = {h: _avaliacao_calma() for h in (0, 12, 24, 48, 72)}
    alerta = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, trajetoria, _isolamento(horizonte=None))
    assert alerta is None


def test_alerta_completo_reproduz_o_exemplo_de_encosta_chuva_e_rota():
    alerta = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, _trajetoria_critica_em_24h(), _isolamento())
    assert alerta is not None
    texto = alerta.mensagem_detalhada
    assert "Encosta de 38 graus voltada para o Sul" in texto
    assert "180 mm em 72h" in texto
    assert "Rua da Encosta" in texto
    assert "+24h" in texto
    assert alerta.nivel_operacional in ("LARANJA", "VERMELHO")


def test_sms_e_compacto_e_carrega_os_mesmos_fatos():
    alerta = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, _trajetoria_critica_em_24h(), _isolamento())
    assert len(alerta.mensagem_sms) < 320  # no maximo 2 segmentos de SMS
    assert alerta.mensagem_sms.startswith("[A.I.GIS] SAO JOSE DO RIO PRETO - ALERTA")
    assert "38°" in alerta.mensagem_sms
    assert "Rua da Encosta" in alerta.mensagem_sms
    # cada fragmento e uma frase: nada de "chuva prevista" solto, em minuscula, apos um ponto
    corpo = alerta.mensagem_sms.split("ALERTA", 1)[1].split(". ", 1)[1]
    assert all(frase[0].isupper() for frase in corpo.split(". ") if frase)


def test_malha_sintetica_nao_conclui_nada_sobre_rotas():
    """
    Uma grade sintetica nao e um dado do mundo: nem o nome da via, nem o
    horizonte de corte, nem a frase "rota permanece viavel" podem sair dela.
    """
    iso = _isolamento(via="Via sintetica sint_0_0-sint_0_1", sintetico=True)
    alerta = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, _trajetoria_critica_em_24h(), iso)
    assert alerta is not None  # o risco geral e ALTO, entao ha alerta; so a parte de rota e omitida
    texto = alerta.mensagem_detalhada
    assert "sintetica" not in texto.lower()
    assert "Via sintetica" not in alerta.mensagem_sms
    assert "cortada" not in texto and "permanece viavel" not in texto and "Evacue antes" not in texto
    assert "malha viaria real" in texto and "indisponivel" in texto
    assert "rota" not in alerta.mensagem_sms.lower()
    assert alerta.usando_grafo_sintetico is True
    # o terreno (elevacao real da Open-Meteo) continua valendo:
    assert "Encosta de 38 graus voltada para o Sul" in texto


def test_isolamento_so_em_malha_sintetica_nao_dispara_alerta_com_risco_baixo():
    trajetoria = {h: _avaliacao_calma() for h in (0, 12, 24, 48, 72)}
    iso = _isolamento(horizonte=12, via=None, sintetico=True)
    assert gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, trajetoria, iso) is None


def test_sem_dado_de_elevacao_nao_inventa_frase_de_encosta():
    alerta = gerar_alerta_hiperlocal(REGIAO, {}, _trajetoria_critica_em_24h(), _isolamento())
    assert alerta is not None
    # A fixture de isolamento usa a via "Rua da Encosta" e a frase de rota
    # contem "...Encosta deve ser cortada", entao substrings genericas dao
    # falso positivo. O criterio e o padrao real da frase de terreno:
    # "Encosta de <numero> graus".
    assert re.search(r"Encosta de \d+ graus", alerta.mensagem_detalhada) is None
    assert "voltada para" not in alerta.mensagem_detalhada
    assert "graus" not in alerta.mensagem_detalhada
    assert "Rua da Encosta" in alerta.mensagem_detalhada  # a via, essa sim, continua citada


def test_terreno_plano_nao_gera_aviso_de_escorregamento():
    plano = {"declividade_pct": 3.0, "declividade_graus": 2.0, "aspecto_graus": 90.0, "aspecto_cardinal": "Leste", "elevacao_m": 500.0}
    alerta = gerar_alerta_hiperlocal(REGIAO, plano, _trajetoria_critica_em_24h(), _isolamento())
    assert alerta is not None
    assert "escorregamento do talude" not in alerta.mensagem_detalhada
    assert "baixa declividade" in alerta.mensagem_detalhada


def test_corpo_hidrico_so_aparece_quando_a_distancia_e_conhecida_e_proxima():
    traj = _trajetoria_critica_em_24h()
    com_agua = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(), distancia_agua_m=80.0)
    sem_dado = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(), distancia_agua_m=None)
    longe = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(), distancia_agua_m=400.0)
    assert "Corpo hidrico a cerca de 80 m" in com_agua.mensagem_detalhada
    assert "Corpo hidrico" not in sem_dado.mensagem_detalhada
    assert "Corpo hidrico" not in longe.mensagem_detalhada


def test_sem_corte_nunca_afirma_que_a_rota_esta_livre_e_diz_o_que_foi_avaliado():
    """
    A frase "a rota permanece viavel" era a falsa garantia: saia mesmo quando o
    alagamento nem tinha sido avaliado. Agora o melhor que o alerta diz e que
    a analise nao identificou corte — e o que foi e o que nao foi avaliado.
    """
    traj = _trajetoria_critica_em_24h()

    completo = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(horizonte=None, alag=ALAG_COMPLETO))
    assert "Nenhum corte da rota de saida identificado" in completo.mensagem_detalhada
    assert "nao e garantia" in completo.mensagem_detalhada

    parcial = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(horizonte=None, alag=ALAG_PARCIAL))
    assert "avaliado so parcialmente" in parcial.mensagem_detalhada
    assert "nao e garantia" in parcial.mensagem_detalhada

    nao_avaliado = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(horizonte=None, alag=ALAG_NAO_AVALIADO))
    assert "alagamento da rota de saida nao foi avaliado" in nao_avaliado.mensagem_detalhada
    assert "pode estar sujeita a alagamento" in nao_avaliado.mensagem_detalhada
    assert "Alagamento da rota nao avaliado" in nao_avaliado.mensagem_sms, "quem le so o SMS precisa ver a ressalva"
    assert "Nenhum corte" not in nao_avaliado.mensagem_detalhada, "sem avaliar alagamento, nao se pode nem dizer 'nenhum corte'"


def test_nenhuma_combinacao_de_entradas_gera_a_frase_de_rota_livre():
    traj = _trajetoria_critica_em_24h()
    for alag in ({}, ALAG_COMPLETO, ALAG_PARCIAL, ALAG_NAO_AVALIADO):
        for horizonte in (None, 0, 24):
            for sintetico in (False, True):
                alerta = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(horizonte=horizonte, alag=alag, sintetico=sintetico))
                for texto in (alerta.mensagem_detalhada, alerta.mensagem_sms):
                    assert "permanece viavel" not in texto and "rota livre" not in texto.lower()


def test_isolamento_dispara_alerta_mesmo_com_risco_geral_baixo():
    trajetoria = {h: _avaliacao_calma() for h in (0, 12, 24, 48, 72)}
    alerta = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, trajetoria, _isolamento(horizonte=12))
    assert alerta is not None
    assert "+12h" in alerta.mensagem_detalhada


def test_extrair_terreno_no_usa_a_aresta_mais_inclinada_e_converte_para_graus():
    grafo = nx.MultiDiGraph()
    grafo.add_node("n", y=0, x=0, elevacao_m=520.0)
    grafo.add_node("a", y=0, x=0)
    grafo.add_node("b", y=0, x=0)
    grafo.add_edge("n", "a", declividade_pct=10.0, aspecto_graus=90.0)
    grafo.add_edge("b", "n", declividade_pct=78.0, aspecto_graus=180.0)  # a mais inclinada, so de entrada
    terreno = extrair_terreno_no(grafo, "n")
    assert terreno["declividade_pct"] == 78.0
    assert terreno["declividade_graus"] == 38.0  # atan(0.78) ~ 37.96
    assert terreno["aspecto_cardinal"] == "Sul"
    assert terreno["elevacao_m"] == 520.0


def test_extrair_terreno_no_sem_declividade_retorna_vazio():
    grafo = nx.MultiDiGraph()
    grafo.add_node("n", y=0, x=0)
    grafo.add_node("a", y=0, x=0)
    grafo.add_edge("n", "a", declividade_pct=None, aspecto_graus=None)
    assert extrair_terreno_no(grafo, "n") == {}


def test_nos_seguros_por_perimetro_retorna_so_nos_da_borda():
    grafo = nx.MultiDiGraph()
    grafo.add_node("centro", y=0.0, x=0.0)
    grafo.add_node("perto", y=0.001, x=0.0)
    grafo.add_node("longe", y=0.05, x=0.0)
    seguros = nos_seguros_por_perimetro(grafo, "centro")
    assert seguros == ["longe"]


def test_distancia_corpo_hidrico_sem_osmnx_retorna_none_nao_zero():
    # None = "nao sei" — nunca pode virar "nao ha agua por perto".
    assert buscar_distancia_corpo_hidrico_m(REGIAO) is None


def test_causa_do_corte_aparece_na_mensagem_e_no_sms():
    traj = _trajetoria_critica_em_24h()
    alag = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(motivos=["alagamento"]))
    assert "deve ser cortada em ate +24h (alagamento)" in alag.mensagem_detalhada
    assert "(alagamento)" in alag.mensagem_sms

    ambos = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(motivos=["alagamento", "deslizamento"]))
    assert "(alagamento e risco de deslizamento)" in ambos.mensagem_detalhada

    vento = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(motivos=["tempestade"]))
    assert "(queda de arvores e postes)" in vento.mensagem_detalhada

    sem_causa = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, _isolamento(motivos=[]))
    assert "(" not in sem_causa.mensagem_detalhada.split("rota de saida", 1)[1].split("Evacue", 1)[0]


def test_malha_desconexa_e_inconclusiva_e_nao_manda_evacuar():
    traj = _trajetoria_critica_em_24h()
    iso = _isolamento(horizonte=None, desconexa=True)
    alerta = gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, traj, iso)
    assert alerta is not None  # o risco geral e ALTO: ha alerta, mas nada de ordem de evacuacao por rota
    assert "inconclusiva" in alerta.mensagem_detalhada
    assert "Evacue antes" not in alerta.mensagem_detalhada and "cortada" not in alerta.mensagem_detalhada
    assert "Isto nao e um achado de risco" in alerta.mensagem_detalhada

    calma = {h: _avaliacao_calma() for h in (0, 12, 24, 48, 72)}
    assert gerar_alerta_hiperlocal(REGIAO, TERRENO_38_GRAUS_SUL, calma, iso) is None, \
        "artefato de malha com risco baixo nao pode disparar alerta"


def test_ponto_em_baixada_junto_ao_rio_e_descrito_pela_cota_e_nao_so_pela_distancia():
    alag = {"suscetivel": True, "motivos": ["proximidade_agua_cota_baixa"], "dist_agua_m": 99.0, "hand_m": 3.0,
            "posicao_relativa_m": None}
    alerta = gerar_alerta_hiperlocal(REGIAO, {}, _trajetoria_critica_em_24h(), _isolamento(), distancia_agua_m=80.0, alagamento_ponto=alag)
    texto = alerta.mensagem_detalhada
    assert "Ponto a cerca de 99 m de corpo hidrico e apenas 3 m acima dele: risco de alagamento." in texto
    assert "Corpo hidrico a cerca de" not in texto, "a frase por cota substitui a de simples proximidade (sem duplicar)"
    assert "Baixada a 99 m de corpo hidrico, risco de alagamento" in alerta.mensagem_sms


def test_ponto_em_fundo_de_vale_e_descrito():
    alag = {"suscetivel": True, "motivos": ["fundo_de_vale"], "dist_agua_m": None, "hand_m": None, "posicao_relativa_m": -10.0}
    alerta = gerar_alerta_hiperlocal(REGIAO, {}, _trajetoria_critica_em_24h(), _isolamento(), alagamento_ponto=alag)
    assert "Ponto em fundo de vale (cerca de 10 m abaixo do entorno)" in alerta.mensagem_detalhada
    assert "Fundo de vale, risco de alagamento" in alerta.mensagem_sms


def test_aviso_de_alagamento_do_ponto_so_vale_com_chuva_ativa_e_ponto_suscetivel():
    alag = {"suscetivel": True, "motivos": ["fundo_de_vale"], "posicao_relativa_m": -10.0}
    # tempestade critica, mas enchente baixa: vento nao alaga, entao nenhuma frase de alagamento do ponto
    def av(e, t):
        return agregar_riscos("sjrp_teste", REGIAO.nome, [calcular_risco_enchente(5.0, 0.1, 0.1, 0.1, 5.0), RiskScore("tempestade", t, True, "", {})])
    traj_vento = {h: av(5.0, 95.0) for h in (0, 12, 24, 48, 72)}
    sem_chuva = gerar_alerta_hiperlocal(REGIAO, {}, traj_vento, _isolamento(horizonte=None, alag=ALAG_COMPLETO), alagamento_ponto=alag)
    assert sem_chuva is not None and "fundo de vale" not in sem_chuva.mensagem_detalhada

    nao_suscetivel = {"suscetivel": False, "motivos": []}
    sem_flag = gerar_alerta_hiperlocal(REGIAO, {}, _trajetoria_critica_em_24h(), _isolamento(), alagamento_ponto=nao_suscetivel)
    assert "fundo de vale" not in sem_flag.mensagem_detalhada and "apenas" not in sem_flag.mensagem_detalhada


def test_extrair_alagamento_no_distingue_nao_avaliado_de_avaliado_e_nao_suscetivel():
    import networkx as nx
    from aigis.hyperlocal_alert import extrair_alagamento_no
    g = nx.MultiDiGraph()
    g.add_node("nao_anotado", y=0, x=0)
    g.add_node("ok", y=0, x=0, suscetivel_alagamento=False, motivos_alagamento=[], hand_m=20.0, dist_agua_m=100.0, posicao_relativa_m=1.0)
    g.add_node("baixada", y=0, x=0, suscetivel_alagamento=True, motivos_alagamento=["fundo_de_vale"], hand_m=None, dist_agua_m=None, posicao_relativa_m=-8.0)
    assert extrair_alagamento_no(g, "nao_anotado") == {}, "nada avaliado"
    assert extrair_alagamento_no(g, "ok")["suscetivel"] is False, "avaliado e nao suscetivel"
    assert extrair_alagamento_no(g, "baixada") == {"suscetivel": True, "motivos": ["fundo_de_vale"], "hand_m": None, "dist_agua_m": None, "posicao_relativa_m": -8.0}


def test_sms_do_caso_mais_cheio_continua_dentro_de_dois_segmentos():
    """Terreno + chuva + baixada + rota com causa: o SMS mais longo possivel nao pode estourar 2 segmentos (< 320)."""
    alag = {"suscetivel": True, "motivos": ["proximidade_agua_cota_baixa"], "dist_agua_m": 99.0, "hand_m": 3.0}
    alerta = gerar_alerta_hiperlocal(
        REGIAO, TERRENO_38_GRAUS_SUL, _trajetoria_critica_em_24h(),
        _isolamento(motivos=["alagamento", "deslizamento"]), alagamento_ponto=alag,
    )
    assert len(alerta.mensagem_sms) < 320, f"SMS com {len(alerta.mensagem_sms)} caracteres"
