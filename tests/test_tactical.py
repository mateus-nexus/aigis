"""
Testes unitarios do modulo de protocolo tatico (aigis/tactical.py).

Usa dados sinteticos, sem dependencia de rede.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from aigis.risk_models import RiskScore  # noqa: E402
from aigis.tactical import gerar_protocolo  # noqa: E402


def test_protocolo_nivel_verde_sem_ameaca_dominante():
    escores = {"enchente": RiskScore("enchente", 5.0, True, "sem risco relevante", {})}
    protocolo = gerar_protocolo("BAIXO", 5.0, escores)
    assert protocolo.nivel_operacional == "VERDE"
    assert protocolo.acoes_recomendadas  # sempre ha pelo menos a acao de rotina


def test_protocolo_nivel_vermelho_para_critico():
    escores = {
        "tempestade": RiskScore("tempestade", 92.0, True, "tempestade severa", {}),
        "enchente": RiskScore("enchente", 40.0, True, "moderado", {}),
    }
    protocolo = gerar_protocolo("CRITICO", 88.0, escores)
    assert protocolo.nivel_operacional == "VERMELHO"
    assert protocolo.ameaca_principal_tipo == "tempestade"
    assert len(protocolo.acoes_recomendadas) >= 2


def test_protocolo_ignora_ameaca_nao_confiavel_ao_escolher_dominante():
    escores = {
        "incendio": RiskScore("incendio", 99.0, False, "dados ausentes", {}),
        "seca": RiskScore("seca", 60.0, True, "deficit real", {}),
    }
    protocolo = gerar_protocolo("ALTO", 60.0, escores)
    # a ameaca de escore 99 nao e confiavel; a dominante deve ser a seca
    assert protocolo.ameaca_principal_tipo == "seca"


def test_protocolo_urgencia_varia_por_nivel_operacional():
    escores = {"enchente": RiskScore("enchente", 55.0, True, "moderado-alto", {})}
    protocolo_moderado = gerar_protocolo("MODERADO", 55.0, escores)
    protocolo_critico = gerar_protocolo("CRITICO", 90.0, escores)
    # as listas de acoes devem ser diferentes entre nivel preparatorio e urgente
    assert protocolo_moderado.acoes_recomendadas != protocolo_critico.acoes_recomendadas


def test_protocolo_to_dict_tem_formato_esperado():
    escores = {"onda_de_calor": RiskScore("onda_de_calor", 80.0, True, "calor extremo", {})}
    protocolo = gerar_protocolo("ALTO", 80.0, escores)
    d = protocolo.to_dict()
    assert set(["nivel_operacional", "cor", "ameaca_principal", "janela_critica_horas", "acoes_recomendadas"]) <= set(d.keys())
    assert d["ameaca_principal"]["tipo"] == "onda_de_calor"
