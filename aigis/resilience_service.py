"""
aigis/resilience_service.py

Orquestra os modulos opcionais de resiliencia (rotas + alerta hiperlocal)
para uma regiao: monta a malha viaria, anota o relevo, calcula o
Time-to-Isolation sobre a trajetoria preditiva e gera o alerta hiperlocal.

Duas protecoes que existem por causa de modos de falha silenciosos:

1. Cobertura de elevacao. Sem declividade, nenhuma aresta pode ser marcada
   "em risco" e o calculo concluiria que a rota "nunca isola" — uma
   garantia falsa nascida de um dado ausente. Se menos de metade das
   arestas tem declividade, a analise de rotas NAO e executada e a
   resposta diz isso explicitamente (`aviso`).
2. Cache. Montar a malha e anotar elevacao custa dezenas de chamadas de
   rede, e o relevo nao muda: o resultado e guardado por 24 h. Mas so
   quando a elevacao realmente cobriu a malha — uma falha transitoria da
   API de elevacao nao pode ficar presa no cache por um dia.

3. Alagamento. Declividade so enxerga escorregamento; rua que alaga e rua
   PLANA em baixada junto a um rio. A malha e anotada com cota acima da
   drenagem (HAND) e fundo de vale (ver aigis/route_resilience.py) e o
   resultado informa o que foi e o que NAO foi avaliado. "Alagamento nao
   avaliado" nunca pode ser lido como "sem alagamento": vira `aviso` e uma
   ressalva explicita no texto do alerta.

Tudo aqui e tolerante a ausencia de dependencias opcionais: sem
networkx a funcao devolve um `aviso`, nunca levanta excecao para a API.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from aigis.config import Region
from aigis.hyperlocal_alert import (
    AlertaHiperlocal,
    extrair_alagamento_no,
    extrair_terreno_no,
    gerar_alerta_hiperlocal,
    nos_seguros_por_perimetro,
)
from aigis.route_resilience import (
    LimiaresIsolamento,
    RedeViariaIndisponivel,
    ResultadoIsolamento,
    anotar_elevacao_e_declividade,
    anotar_suscetibilidade_alagamento,
    buscar_pontos_agua,
    calcular_tempo_para_isolamento,
    construir_grafo_viario,
    distancia_minima_agua_m,
    no_mais_proximo,
)

logger = logging.getLogger("aigis.resilience_service")

TTL_CACHE_GRAFO_S = 24 * 3600
# Malha sem dados de corpos hidricos (consulta falhou ou OSMnx ausente): relevo e estavel, mas o
# "nao sei" da agua nao pode ficar preso por um dia; tenta de novo em poucos minutos.
TTL_CACHE_SEM_AGUA_S = 10 * 60
COBERTURA_MINIMA_DECLIVIDADE = 0.5

_cache: dict[Any, dict[str, Any]] = {}


def exigir_malha_real() -> bool:
    """
    AIGIS_EXIGIR_MALHA_REAL=1 desliga o fallback sintetico: sem malha real do
    OpenStreetMap a analise de rotas nao e executada e o `aviso` explica o
    motivo. Use ao testar com dados reais, para que uma falha do OSMnx nao
    passe despercebida.
    """
    return os.environ.get("AIGIS_EXIGIR_MALHA_REAL", "").strip().lower() in ("1", "true", "sim", "yes")


def limiares_padrao() -> LimiaresIsolamento:
    """Limiares padrao, com o raio da malha ajustavel por AIGIS_RAIO_BUSCA_KM (limitado a 0,2-5 km)."""
    bruto = os.environ.get("AIGIS_RAIO_BUSCA_KM", "").strip()
    if not bruto:
        return LimiaresIsolamento()
    try:
        raio = float(bruto.replace(",", "."))
    except ValueError:
        logger.warning("AIGIS_RAIO_BUSCA_KM invalido (%r); usando o padrao.", bruto)
        return LimiaresIsolamento()
    return replace(LimiaresIsolamento(), raio_busca_km=min(5.0, max(0.2, raio)))


@dataclass
class AnalisePonto:
    isolamento: Optional[ResultadoIsolamento]
    alerta: Optional[AlertaHiperlocal]
    cobertura_declividade_pct: float
    fonte_malha: Optional[str]  # "osmnx", "grade_sintetica" ou None se a malha nao foi montada
    aviso: Optional[str]
    alagamento: dict[str, Any] = field(default_factory=dict)  # o que de fato foi avaliado sobre alagamento

    @property
    def isolamento_horas_confiavel(self) -> Optional[int]:
        """Horizonte de isolamento SO quando vem de malha real; None caso contrario."""
        if self.isolamento is None or self.isolamento.usando_grafo_sintetico:
            return None
        return self.isolamento.horizonte_isolamento_horas

    def to_dict(self) -> dict[str, Any]:
        return {
            "isolamento": self.isolamento.to_dict() if self.isolamento else None,
            "alerta_hiperlocal": self.alerta.to_dict() if self.alerta else None,
            "cobertura_declividade_pct": self.cobertura_declividade_pct,
            "fonte_malha": self.fonte_malha,
            "aviso": self.aviso,
            "alagamento": self.alagamento,
        }


def _cobertura_declividade(grafo: Any) -> float:
    total = grafo.number_of_edges()
    if total == 0:
        return 0.0
    com_dado = sum(1 for _u, _v, d in grafo.edges(data=True) if d.get("declividade_pct") is not None)
    return com_dado / total


def _preparar(
    region: Region,
    abrigos: Optional[list[tuple[float, float]]],
    limiares: LimiaresIsolamento,
    exigir_real: bool,
) -> tuple[Any, str, list[str], float, Optional[list[dict[str, Any]]]]:
    # exigir_real entra na chave: uma grade sintetica guardada antes nao pode ser servida a quem exige malha real.
    chave = (region.id, tuple(sorted(abrigos)) if abrigos else None, limiares.raio_busca_km, exigir_real)
    entrada = _cache.get(chave)
    if entrada and (time.time() - entrada["ts"]) < entrada["ttl"]:
        return entrada["dados"]

    grafo = construir_grafo_viario(region, limiares, permitir_fallback=not exigir_real)
    if grafo.number_of_nodes() > limiares.max_nos_analise:
        # Antes de gastar centenas de chamadas de elevacao: a API tem limite de uso gratuito.
        raise ValueError(
            f"A malha viaria tem {grafo.number_of_nodes()} nos (limite {limiares.max_nos_analise}); reduza o "
            f"raio de busca (atual {limiares.raio_busca_km} km) com AIGIS_RAIO_BUSCA_KM."
        )
    grafo = anotar_elevacao_e_declividade(grafo)
    origem = no_mais_proximo(grafo, region.latitude, region.longitude)
    if origem is None:
        raise ValueError("Nao foi possivel localizar um no da malha viaria proximo ao ponto.")

    if abrigos:
        seguros: list[str] = []
        for lat, lon in abrigos:
            no = no_mais_proximo(grafo, lat, lon)
            if no is not None and no != origem and no not in seguros:
                seguros.append(no)
    else:
        seguros = nos_seguros_por_perimetro(grafo, origem)
    if not seguros:
        raise ValueError("Nenhuma zona segura encontrada para calcular a rota de saida.")

    cobertura = _cobertura_declividade(grafo)
    pontos_agua: Optional[list[dict[str, Any]]] = None
    if cobertura >= COBERTURA_MINIMA_DECLIVIDADE:
        # Alagamento exige cota dos nos; sem elevacao nao ha nem HAND nem fundo de vale.
        pontos_agua = buscar_pontos_agua(region, limiares)
        anotar_suscetibilidade_alagamento(grafo, pontos_agua, limiares)

    dados = (grafo, origem, seguros, cobertura, pontos_agua)
    if cobertura >= COBERTURA_MINIMA_DECLIVIDADE:
        ttl = TTL_CACHE_GRAFO_S if pontos_agua is not None else TTL_CACHE_SEM_AGUA_S
        _cache[chave] = {"ts": time.time(), "ttl": ttl, "dados": dados}
    return dados


def _avisos_de_alagamento(resumo: dict[str, Any]) -> list[str]:
    """Traduz o que o resumo de alagamento diz que NAO foi avaliado em avisos legiveis."""
    if not resumo:
        return []
    if not resumo.get("executada"):
        return ["Alagamento nao avaliado: sem corpos hidricos mapeados e sem relevo suficiente na vizinhanca."]
    faltas = []
    if not resumo.get("agua_avaliada"):
        faltas.append("sem dados de corpos hidricos (OSMnx ou rede indisponivel)")
    if not resumo.get("vale_avaliado"):
        faltas.append("relevo local insuficiente para detectar fundos de vale")
    return [f"Alagamento avaliado parcialmente: {'; '.join(faltas)}."] if faltas else []


def analisar_ponto(
    region: Region,
    trajetoria: dict[int, Any],
    abrigos: Optional[list[tuple[float, float]]] = None,
    limiares: Optional[LimiaresIsolamento] = None,
    exigir_real: Optional[bool] = None,
) -> AnalisePonto:
    """
    Executa a analise completa de um ponto. Nunca levanta excecao: qualquer
    falha vira `aviso`, e a API continua respondendo com o que for possivel.
    """
    limiares = limiares or limiares_padrao()
    exigir = exigir_malha_real() if exigir_real is None else exigir_real
    try:
        grafo, origem, seguros, cobertura, pontos_agua = _preparar(region, abrigos, limiares, exigir)
    except RedeViariaIndisponivel as exc:
        return AnalisePonto(None, None, 0.0, None, str(exc))
    except ValueError as exc:
        return AnalisePonto(None, None, 0.0, None, str(exc))
    except Exception as exc:  # noqa: BLE001 - a API nao pode cair por falha de um modulo opcional
        logger.exception("Falha ao preparar a malha viaria de %s", region.id)
        return AnalisePonto(None, None, 0.0, None, f"Falha ao preparar a malha viaria: {exc}")

    fonte = str(grafo.graph.get("fonte")) if grafo.graph.get("fonte") else None
    cobertura_pct = round(cobertura * 100.0, 1)
    avisos: list[str] = []
    isolamento: Optional[ResultadoIsolamento] = None
    resumo_alagamento: dict[str, Any] = dict(grafo.graph.get("alagamento", {}))

    if cobertura < COBERTURA_MINIMA_DECLIVIDADE:
        avisos.append(
            f"Elevacao indisponivel para {100 - cobertura_pct:.0f}% da malha: analise de rotas nao executada "
            "(sem declividade, o resultado 'a rota nunca isola' seria uma garantia falsa)."
        )
    else:
        try:
            isolamento = calcular_tempo_para_isolamento(grafo, origem, seguros, trajetoria, limiares)
        except ValueError as exc:
            avisos.append(str(exc))
        avisos.extend(_avisos_de_alagamento(resumo_alagamento))

    terreno = extrair_terreno_no(grafo, origem) if cobertura > 0 else {}
    alagamento_ponto = extrair_alagamento_no(grafo, origem)
    # Distancia ao corpo hidrico a partir dos MESMOS pontos ja consultados: uma unica ida ao Overpass.
    distancia_agua = distancia_minima_agua_m(region.latitude, region.longitude, pontos_agua)
    alerta = gerar_alerta_hiperlocal(
        region, terreno, trajetoria, isolamento, distancia_agua, alagamento_ponto=alagamento_ponto
    )

    return AnalisePonto(
        isolamento=isolamento,
        alerta=alerta,
        cobertura_declividade_pct=cobertura_pct,
        fonte_malha=fonte,
        aviso=" | ".join(avisos) if avisos else None,
        alagamento=resumo_alagamento,
    )


def preparar_malha(
    region: Region,
    abrigos: Optional[list[tuple[float, float]]] = None,
    limiares: Optional[LimiaresIsolamento] = None,
    exigir_real: bool = False,
) -> tuple[Any, str, list[str], float, Optional[list[dict[str, Any]]]]:
    """
    Monta (ou recupera do cache) a malha anotada de uma regiao, SEM calcular
    risco: devolve (grafo, no_origem, nos_seguros, cobertura_de_elevacao,
    pontos_de_agua). Levanta a excecao original em caso de falha — ao
    contrario de `analisar_ponto`, que a converte em `aviso`. Usada pela
    ferramenta de diagnostico (aigis/diagnostico_osm.py).
    """
    return _preparar(region, abrigos, limiares or limiares_padrao(), exigir_real)
