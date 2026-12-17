"""
Agregador do A.I.GIS.

Recebe os escores individuais de cada ameaca (calculados em
aigis/risk_models.py) para uma regiao e produz uma RegionRiskAssessment:
um objeto unico que representa a situacao de risco completa da regiao na
janela de 24 a 72 horas, com um escore composto e uma classificacao geral
de severidade.

O escore composto NAO e uma media simples: ele usa o maior escore
individual como piso (o sistema nao deve "diluir" um risco critico isolado,
como um ciclone se aproximando, apenas porque as outras cinco ameacas estao
baixas) combinado com uma media ponderada por aigis.config.AggregatorWeights
para capturar efeitos combinados (por exemplo, chuva forte e solo saturado
juntos aumentam mais o risco do que qualquer um dos dois isoladamente).

A avaliacao tambem carrega um indicador de cobertura de dados
(`cobertura_dados_pct`): a fracao das seis ameacas que puderam ser
calculadas com dados completos das fontes publicas. Um escore de risco
calculado com fontes de dados parcialmente indisponiveis ainda e util,
mas o sistema nao deve apresentar essa avaliacao com a mesma confianca de
uma calculada com cobertura total — por isso o indicador fica explicito
tanto na API quanto no painel, em vez de ficar apenas implicito no campo
`confiavel` de cada ameaca individualmente.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from aigis.config import AggregatorWeights, FORECAST_WINDOW_MAX_HOURS, FORECAST_WINDOW_MIN_HOURS, RiskThresholds
from aigis.risk_models import RiskScore
from aigis.tactical import gerar_protocolo


@dataclass
class RegionRiskAssessment:
    region_id: str
    region_nome: str
    avaliado_em: datetime
    janela_horas: tuple[int, int]
    escores: dict[str, RiskScore]
    escore_composto: float
    nivel_geral: str
    cobertura_dados_pct: float = 100.0

    def to_dict(self) -> dict:
        protocolo = gerar_protocolo(
            nivel_geral=self.nivel_geral,
            escore_composto=self.escore_composto,
            escores=self.escores,
            janela_horas=self.janela_horas,
        )
        return {
            "region_id": self.region_id,
            "region_nome": self.region_nome,
            "avaliado_em": self.avaliado_em.isoformat(),
            "janela_horas": list(self.janela_horas),
            "escore_composto": self.escore_composto,
            "nivel_geral": self.nivel_geral,
            "cobertura_dados_pct": self.cobertura_dados_pct,
            "protocolo_resposta": protocolo.to_dict(),
            "ameacas": {
                nome: {
                    "escore": escore.escore,
                    "confiavel": escore.confiavel,
                    "detalhes": escore.detalhes,
                    "metricas": escore.metricas,
                }
                for nome, escore in self.escores.items()
            },
        }


_PESO_POR_TIPO = {
    "enchente": "flood",
    "tempestade": "storm",
    "onda_de_calor": "heat",
    "seca": "drought",
    "incendio": "wildfire",
    "sismo_replica": "seismic",
}


def agregar_riscos(
    region_id: str,
    region_nome: str,
    escores: list[RiskScore],
    pesos: AggregatorWeights = AggregatorWeights(),
    limiares: RiskThresholds = RiskThresholds(),
) -> RegionRiskAssessment:
    """Combina uma lista de RiskScore individuais em uma avaliacao unica da regiao."""

    mapa_escores = {escore.tipo: escore for escore in escores}

    if not mapa_escores:
        return RegionRiskAssessment(
            region_id=region_id,
            region_nome=region_nome,
            avaliado_em=datetime.now(timezone.utc),
            janela_horas=(FORECAST_WINDOW_MIN_HOURS, FORECAST_WINDOW_MAX_HOURS),
            escores={},
            escore_composto=0.0,
            nivel_geral="BAIXO",
            cobertura_dados_pct=0.0,
        )

    soma_ponderada = 0.0
    soma_pesos = 0.0
    maior_escore_confiavel = 0.0
    maior_escore_qualquer = 0.0
    total_confiaveis = 0

    for tipo, escore in mapa_escores.items():
        chave_peso = _PESO_POR_TIPO.get(tipo, "flood")
        peso = getattr(pesos, chave_peso, 1.0)
        # Escores calculados sem dados confiaveis pesam menos na media,
        # mas ainda podem contribuir para o piso de "maior escore" com peso
        # reduzido, evitando que dados ausentes mascarem um risco real.
        peso_efetivo = peso if escore.confiavel else peso * 0.3
        soma_ponderada += escore.escore * peso_efetivo
        soma_pesos += peso_efetivo
        maior_escore_qualquer = max(maior_escore_qualquer, escore.escore)
        if escore.confiavel:
            maior_escore_confiavel = max(maior_escore_confiavel, escore.escore)
            total_confiaveis += 1

    media_ponderada = (soma_ponderada / soma_pesos) if soma_pesos > 0 else 0.0

    # Piso de seguranca: usa o maior escore CONFIAVEL quando existe pelo
    # menos um. Quando nenhuma ameaca tem dados confiaveis (cobertura de
    # dados 0%), recorre ao maior escore disponivel mesmo que parcial —
    # sem isso, um sinal real capturado por dados parciais (por exemplo,
    # um percentil de vazao alto vindo de uma fonte que respondeu, mesmo
    # que as demais fontes daquele mesmo horizonte tenham falhado) seria
    # silenciosamente zerado e o escore composto pareceria falsamente
    # baixo. A baixa cobertura continua visivel via cobertura_dados_pct,
    # entao a incerteza nao fica escondida — so nao fica descartada.
    maior_escore = maior_escore_confiavel if total_confiaveis > 0 else maior_escore_qualquer

    # Escore composto = 60% do maior risco individual (piso de seguranca,
    # ver acima) + 40% da media ponderada de todas as ameacas (efeito
    # combinado). Isso garante que uma unica ameaca critica nunca seja
    # diluida, mas tambem reconhece o agravamento quando varias ameacas
    # moderadas ocorrem simultaneamente.
    escore_composto = round(0.6 * maior_escore + 0.4 * media_ponderada, 1)
    nivel_geral = limiares.classificar(escore_composto)
    cobertura_dados_pct = round(100.0 * total_confiaveis / len(mapa_escores), 1)

    return RegionRiskAssessment(
        region_id=region_id,
        region_nome=region_nome,
        avaliado_em=datetime.now(timezone.utc),
        janela_horas=(FORECAST_WINDOW_MIN_HOURS, FORECAST_WINDOW_MAX_HOURS),
        escores=mapa_escores,
        escore_composto=escore_composto,
        nivel_geral=nivel_geral,
        cobertura_dados_pct=cobertura_dados_pct,
    )
