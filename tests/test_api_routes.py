"""
Teste de regressao para ordem de rotas da API (aigis/api.py).

Contexto do bug que este teste previne: o FastAPI/Starlette casa rotas na
ORDEM em que sao declaradas, nao pela mais especifica primeiro. Uma rota
parametrizada como `/risk/{region_id}` casa com QUALQUER caminho de um
segmento so — incluindo `/risk/current` ou `/risk/trajectory`. Se ela for
declarada ANTES dessas rotas literais, elas ficam inalcancaveis: toda
chamada a `/risk/current` ou `/risk/trajectory` cai em `/risk/{region_id}`
com region_id="current" ou "trajectory", nenhuma regiao com esse id existe,
e a API responde 404 — exatamente o sintoma relatado pelo usuario como
"falha ao calcular a previsao" na linha do tempo preditiva do painel web.

Este teste NAO importa aigis.api (que depende do FastAPI, indisponivel
neste ambiente de testes) — ele le o arquivo fonte e simula o casador de
rotas do Starlette (mesma logica: `{nome}` vira um grupo regex de um
segmento, ancorado no inicio e no fim do caminho) para verificar que toda
rota literal sob um prefixo compartilhado com uma rota parametrizada
aparece ANTES dela na ordem de declaracao. Se alguem reordenar as rotas em
aigis/api.py e reintroduzir o problema, este teste falha sem precisar de
um servidor real rodando.
"""

import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

API_PATH = os.path.join(os.path.dirname(__file__), "..", "aigis", "api.py")


def _extrair_rotas_em_ordem() -> list[tuple[str, str, str]]:
    """Le aigis/api.py e retorna [(metodo, caminho, nome_funcao), ...] na ordem de declaracao."""
    with open(API_PATH, encoding="utf-8") as arquivo:
        linhas = arquivo.readlines()

    rotas = []
    for indice, linha in enumerate(linhas):
        m = re.match(r'@app\.(get|post|websocket)\("([^"]+)"', linha.strip())
        if not m:
            continue
        metodo, caminho = m.group(1).upper(), m.group(2)
        for j in range(indice + 1, min(indice + 3, len(linhas))):
            fm = re.match(r"(?:async )?def (\w+)\(", linhas[j].strip())
            if fm:
                rotas.append((metodo, caminho, fm.group(1)))
                break
    return rotas


def _compilar_template(template: str) -> re.Pattern:
    """Replica a compilacao de rota do Starlette: {nome} vira um grupo de um segmento so."""
    partes = template.split("/")
    regex_partes = []
    for parte in partes:
        if parte.startswith("{") and parte.endswith("}"):
            nome = parte[1:-1]
            regex_partes.append(f"(?P<{nome}>[^/]+)")
        else:
            regex_partes.append(re.escape(parte))
    return re.compile("^" + "/".join(regex_partes) + "$")


def _resolver(rotas: list[tuple[str, str, str]], caminho_requisicao: str, metodo: str = "GET") -> str | None:
    """Simula o casamento de rotas do Starlette: primeira rota (na ordem de declaracao) que casa, vence."""
    for m, template, nome in rotas:
        if m != metodo:
            continue
        if _compilar_template(template).match(caminho_requisicao):
            return nome
    return None


def test_risk_current_nao_e_sombreado_por_risk_region_id():
    rotas = _extrair_rotas_em_ordem()
    assert _resolver(rotas, "/risk/current") == "risco_atual_todas_regioes"


def test_risk_trajectory_todas_regioes_nao_e_sombreado():
    rotas = _extrair_rotas_em_ordem()
    assert _resolver(rotas, "/risk/trajectory") == "obter_trajetoria_risco_todas_regioes"


def test_risk_region_id_ainda_funciona_para_ids_reais():
    rotas = _extrair_rotas_em_ordem()
    assert _resolver(rotas, "/risk/sao_paulo_br") == "obter_risco"
    assert _resolver(rotas, "/risk/qualquer_outro_id_de_regiao") == "obter_risco"


def test_risk_region_id_trajectory_funciona_para_ids_reais():
    rotas = _extrair_rotas_em_ordem()
    assert _resolver(rotas, "/risk/sao_paulo_br/trajectory") == "obter_trajetoria_risco"


def test_nenhuma_rota_literal_e_sombreada_por_rota_parametrizada_no_mesmo_prefixo():
    """
    Checagem generica: para cada par de rotas GET que compartilham o mesmo
    numero de segmentos e o mesmo prefixo literal ate a primeira diferenca,
    se uma delas e parametrizada e a outra e literal, a literal deve vir
    primeiro na ordem de declaracao (senao a parametrizada a sombreia).
    """
    rotas = _extrair_rotas_em_ordem()
    rotas_get = [(caminho, nome) for metodo, caminho, nome in rotas if metodo == "GET"]

    for indice_param, (caminho_param, nome_param) in enumerate(rotas_get):
        if "{" not in caminho_param:
            continue
        for caminho_literal, nome_literal in rotas_get[indice_param + 1:]:
            if "{" in caminho_literal:
                continue
            if _compilar_template(caminho_param).match(caminho_literal):
                raise AssertionError(
                    f"Rota literal '{caminho_literal}' ({nome_literal}) declarada DEPOIS da rota "
                    f"parametrizada '{caminho_param}' ({nome_param}) que a sombreia — "
                    f"mova '{caminho_literal}' para antes de '{caminho_param}' em aigis/api.py."
                )


def test_rotas_de_resiliencia_resolvem_para_os_handlers_corretos():
    rotas = _extrair_rotas_em_ordem()
    assert _resolver(rotas, "/risk/sao_paulo_br/hyperlocal") == "obter_alerta_hiperlocal"
    assert _resolver(rotas, "/risk/sao_paulo_br/offline-bundle") == "obter_bundle_offline"
