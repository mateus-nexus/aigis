"""
Testes de regressao do agregador (aigis/aggregator.py).

Cobre especificamente o cenario relatado pelo usuario: quando NENHUMA
ameaca tem dados confiaveis (cobertura de dados 0%), mas uma delas ainda
assim produziu um escore bruto alto a partir de dados parciais, o escore
composto nao deve ser diluido para perto de zero — isso mascararia um
sinal de risco real atras de uma falha de disponibilidade de dados.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from aigis.aggregator import agregar_riscos  # noqa: E402
from aigis.risk_models import RiskScore  # noqa: E402


def test_escore_alto_nao_confiavel_nao_e_diluido_para_perto_de_zero():
    """
    Reproduz o caso relatado: enchente com escore bruto 93.3 mas
    confiavel=False (dados parciais), e as demais ameacas em 0.0 tambem
    nao confiaveis. Antes da correcao, o escore composto saia ~8.7
    (BAIXO); o piso de seguranca deve refletir o maior escore disponivel
    quando nao ha nenhum escore confiavel para ancorar o calculo.
    """
    escores = [
        RiskScore("enchente", 93.3, False, "dados parciais", {"percentil_vazao_pct": 93.3}),
        RiskScore("tempestade", 0.0, False, "sem dados", {}),
        RiskScore("onda_de_calor", 0.0, False, "sem dados", {}),
        RiskScore("seca", 0.0, False, "sem dados", {}),
    ]
    avaliacao = agregar_riscos("teste", "Regiao Teste", escores)

    assert avaliacao.cobertura_dados_pct == 0.0
    # o escore composto deve permanecer proximo do maior escore disponivel
    # (piso de 60% do maior escore, mesmo nao confiavel, quando nenhum
    # escore confiavel existe) — nao mais perto de zero.
    assert avaliacao.escore_composto >= 50.0, (
        f"escore composto {avaliacao.escore_composto} ficou baixo demais "
        "dado um escore bruto de 93.3 disponivel (mesmo nao confiavel)"
    )


def test_escore_confiavel_ainda_e_priorizado_sobre_nao_confiavel():
    """
    Quando ha pelo menos um escore confiavel, o piso de seguranca deve
    continuar usando apenas escores confiaveis (comportamento original,
    mais conservador quando ja existe um sinal confiavel para ancorar).
    """
    escores = [
        RiskScore("enchente", 20.0, True, "dados completos", {}),
        RiskScore("tempestade", 95.0, False, "dados parciais, pico suspeito", {}),
    ]
    avaliacao = agregar_riscos("teste", "Regiao Teste", escores)
    assert avaliacao.cobertura_dados_pct == 50.0
    # o piso deve vir do escore confiavel (20.0), nao do nao confiavel (95.0)
    assert avaliacao.escore_composto < 50.0


def test_cobertura_total_mantem_comportamento_original():
    escores = [
        RiskScore("enchente", 80.0, True, "dados completos", {}),
        RiskScore("tempestade", 70.0, True, "dados completos", {}),
    ]
    avaliacao = agregar_riscos("teste", "Regiao Teste", escores)
    assert avaliacao.cobertura_dados_pct == 100.0
    assert avaliacao.escore_composto >= 70.0
