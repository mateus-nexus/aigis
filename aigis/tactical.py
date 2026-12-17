"""
Modulo de recomendacao tatica do A.I.GIS (Early Action Protocol).

Traduz o resultado numerico do motor de risco (aigis/risk_models.py e
aigis/aggregator.py) em um "Protocolo de Resposta Imediata": um bloco
resumido, pensado para leitura rapida por quem precisa decidir uma acao,
nao para reler o calculo tecnico por tras do numero.

Este modulo nao faz nenhum calculo de risco novo — ele so interpreta um
RegionRiskAssessment ja calculado. Mantido separado de aigis/aggregator.py
de proposito: o agregador e sobre matematica de risco: este modulo e sobre
politica operacional (quais acoes recomendar para qual situacao), o que
muda por motivos diferentes e normalmente mais subjetivos/institucionais
do que a formula de risco em si — separar os dois facilita recalibrar um
sem mexer no outro.
"""

from __future__ import annotations

from dataclasses import dataclass

from aigis.risk_models import RiskScore

# Nivel operacional: mapeamento direto da classificacao de risco
# (aigis.config.RiskThresholds.classificar) para a nomenclatura de cores
# operacionais usada por protocolos de defesa civil (Verde/Amarelo/
# Laranja/Vermelho), mantendo os MESMOS limiares numericos ja calibrados
# em RiskThresholds — nao ha uma segunda escala paralela para recalibrar.
_NIVEL_OPERACIONAL = {
    "BAIXO": "VERDE",
    "MODERADO": "AMARELO",
    "ALTO": "LARANJA",
    "CRITICO": "VERMELHO",
}

_COR_NIVEL_OPERACIONAL = {
    "VERDE": "#00f59b",
    "AMARELO": "#ffb703",
    "LARANJA": "#ff7a1a",
    "VERMELHO": "#ff3366",
}

NOMES_AMEACA_LEGIVEL = {
    "enchente": "Enchente / Inundacao",
    "tempestade": "Tempestade Severa / Ciclone",
    "onda_de_calor": "Onda de Calor",
    "seca": "Seca",
    "incendio": "Incendio Florestal",
    "sismo_replica": "Replica Sismica",
}

# Acoes recomendadas por tipo de ameaca, em dois niveis de urgencia.
# "urgente" se aplica quando a ameaca dominante esta em nivel ALTO ou
# CRITICO; "preparatorio" quando esta em nivel MODERADO. Em nivel BAIXO,
# nenhuma ameaca especifica domina o protocolo (ver _ACOES_ROTINA).
_ACOES_POR_AMEACA: dict[str, dict[str, list[str]]] = {
    "enchente": {
        "urgente": [
            "Colocar equipes de drenagem e desobstrucao de bueiros em prontidao imediata.",
            "Alertar moradores de areas ribeirinhas e de encostas para risco de deslizamento associado.",
            "Pre-posicionar barreiras de contencao e bombas de escoamento nos pontos historicos de alagamento.",
        ],
        "preparatorio": [
            "Inspecionar e desobstruir previamente bueiros e canais de drenagem na regiao.",
            "Monitorar o nivel dos rios e reservatorios proximos com leituras mais frequentes.",
        ],
    },
    "tempestade": {
        "urgente": [
            "Avaliar corte preventivo de energia em linhas expostas a arvores e estruturas frageis.",
            "Suspender ou remanejar atividades ao ar livre e operacoes com equipamentos de icamento.",
            "Reforcar prontidao de equipes de resgate e desobstrucao de vias para queda de arvores/postes.",
        ],
        "preparatorio": [
            "Inspecionar fixacao de estruturas temporarias, andaimes e sinalizacoes suspensas.",
            "Revisar plano de contingencia de energia com a concessionaria local.",
        ],
    },
    "onda_de_calor": {
        "urgente": [
            "Ativar pontos de hidratacao e abrigo climatizado para populacao vulneravel.",
            "Emitir alerta de restricao a atividades fisicas ao ar livre no horario de pico de calor.",
            "Reforcar monitoramento de grupos de risco (idosos, criancas, trabalhadores externos).",
        ],
        "preparatorio": [
            "Divulgar orientacoes de hidratacao e horarios recomendados para atividades externas.",
        ],
    },
    "seca": {
        "urgente": [
            "Acionar plano de racionamento ou priorizacao de uso de agua, se aplicavel.",
            "Monitorar reservatorios e mananciais locais com leitura diaria.",
        ],
        "preparatorio": [
            "Reforcar campanhas de uso consciente de agua na regiao.",
        ],
    },
    "incendio": {
        "urgente": [
            "Posicionar equipes de combate a incendio florestal em pontos estrategicos da regiao.",
            "Restringir queimadas controladas e atividades com risco de ignicao.",
            "Monitorar linhas de transmissao e vegetacao proxima a faixas de servidao.",
        ],
        "preparatorio": [
            "Inspecionar aceiros e faixas de protecao em areas de vegetacao proximas a regiao.",
        ],
    },
    "sismo_replica": {
        "urgente": [
            "Manter rotas de evacuacao e pontos de encontro seguro sinalizados e desobstruidos.",
            "Inspecionar estruturas ja danificadas pelo evento principal antes de reocupacao.",
            "Orientar a populacao sobre procedimento de resposta imediata a novos tremores.",
        ],
        "preparatorio": [
            "Monitorar relatos de danos estruturais decorrentes do evento principal.",
        ],
    },
}

_ACOES_ROTINA = [
    "Manter monitoramento de rotina; nenhuma ameaca especifica exige acao imediata no momento.",
]


@dataclass(frozen=True)
class ProtocoloResposta:
    nivel_operacional: str
    cor: str
    ameaca_principal_tipo: str | None
    ameaca_principal_nome: str | None
    ameaca_principal_escore: float | None
    janela_critica_horas: tuple[int, int]
    acoes_recomendadas: list[str]

    def to_dict(self) -> dict:
        return {
            "nivel_operacional": self.nivel_operacional,
            "cor": self.cor,
            "ameaca_principal": (
                {
                    "tipo": self.ameaca_principal_tipo,
                    "nome": self.ameaca_principal_nome,
                    "escore": self.ameaca_principal_escore,
                }
                if self.ameaca_principal_tipo
                else None
            ),
            "janela_critica_horas": list(self.janela_critica_horas),
            "acoes_recomendadas": self.acoes_recomendadas,
        }


def gerar_protocolo(
    nivel_geral: str,
    escore_composto: float,
    escores: dict[str, RiskScore],
    janela_horas: tuple[int, int] = (24, 72),
) -> ProtocoloResposta:
    """
    Gera o Protocolo de Resposta Imediata a partir de uma avaliacao de
    risco ja calculada: nivel operacional (cor), ameaca dominante e uma
    janela critica, alem de 2 a 3 acoes recomendadas para essa ameaca no
    nivel de urgencia correspondente.
    """
    nivel_operacional = _NIVEL_OPERACIONAL.get(nivel_geral, "VERDE")
    cor = _COR_NIVEL_OPERACIONAL[nivel_operacional]

    # Ameaca dominante: a de maior escore entre as calculadas com dados
    # confiaveis (a mesma logica de "piso de seguranca" usada no escore
    # composto em aigis/aggregator.py) — evita apontar uma ameaca cujo
    # escore alto se deve apenas a dados ausentes.
    candidatas = [e for e in escores.values() if e.confiavel]
    ameaca_dominante = max(candidatas, key=lambda e: e.escore, default=None)

    if ameaca_dominante is None or nivel_operacional == "VERDE":
        return ProtocoloResposta(
            nivel_operacional=nivel_operacional,
            cor=cor,
            ameaca_principal_tipo=ameaca_dominante.tipo if ameaca_dominante else None,
            ameaca_principal_nome=(
                NOMES_AMEACA_LEGIVEL.get(ameaca_dominante.tipo, ameaca_dominante.tipo)
                if ameaca_dominante
                else None
            ),
            ameaca_principal_escore=ameaca_dominante.escore if ameaca_dominante else None,
            janela_critica_horas=janela_horas,
            acoes_recomendadas=list(_ACOES_ROTINA),
        )

    urgencia = "urgente" if nivel_operacional in ("LARANJA", "VERMELHO") else "preparatorio"
    tabela_acoes = _ACOES_POR_AMEACA.get(ameaca_dominante.tipo, {})
    acoes = tabela_acoes.get(urgencia) or list(_ACOES_ROTINA)

    return ProtocoloResposta(
        nivel_operacional=nivel_operacional,
        cor=cor,
        ameaca_principal_tipo=ameaca_dominante.tipo,
        ameaca_principal_nome=NOMES_AMEACA_LEGIVEL.get(ameaca_dominante.tipo, ameaca_dominante.tipo),
        ameaca_principal_escore=ameaca_dominante.escore,
        janela_critica_horas=janela_horas,
        acoes_recomendadas=acoes,
    )
