"""
aigis/hyperlocal_alert.py

Topographic Shadow Alerting: motor de regras DETERMINISTICO que traduz o
terreno imediato de um ponto (declividade, aspecto da vertente, distancia
a corpos hidricos) e o risco ja calculado pelo sistema (trajetoria
preditiva + Time-to-Isolation de aigis/route_resilience.py) em uma
mensagem em linguagem natural, acionavel e curta.

Nao ha modelo de linguagem aqui: e um conjunto de regras e gabaritos de
texto. Isso e deliberado — o mesmo conjunto de entradas sempre produz a
mesma mensagem, o que torna o alerta auditavel e explicavel (qualquer
frase pode ser rastreada ate a regra e ao dado que a gerou).

### Principios de projeto

1. Nunca inventar dado. Cada frase so entra na mensagem se o dado que a
   sustenta existe: sem elevacao, nao ha frase de encosta; sem consulta de
   corpos hidricos, nao ha frase de rio; com grafo sintetico, o nome da
   via NAO e citado (seria um nome ficticio apresentado como real).
2. Combater a fadiga de alerta. Se nao ha motivo real (risco BAIXO em
   todos os horizontes e nenhum isolamento previsto), `gerar_alerta_hiperlocal`
   retorna None: silencio e uma resposta valida. Alertas que disparam
   sempre ensinam o destinatario a ignorar todos.
3. Duas saidas: `mensagem_sms` (compacta, para canal de baixa largura) e
   `mensagem_detalhada` (para painel/rádio), geradas a partir dos mesmos
   fatos, nunca divergentes entre si.

### Limitacao

As regras de encosta (declive e chuva acumulada) sao heuristicas de
engenharia, nao um laudo geotecnico. Ver o aviso em
aigis/route_resilience.py. Esta mensagem orienta; nao substitui a
orientacao oficial da Defesa Civil.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Optional

from aigis.config import Region
from aigis.geo_utils import distancia_haversine_km
from aigis.route_resilience import (
    OSMNX_DISPONIVEL,
    ResultadoIsolamento,
    orientacao_cardinal,
)

if OSMNX_DISPONIVEL:  # pragma: no cover - dependencia opcional, nao disponivel no ambiente de teste
    import osmnx as ox

logger = logging.getLogger("aigis.hyperlocal_alert")

_ORDEM_NIVEL = {"BAIXO": 0, "MODERADO": 1, "ALTO": 2, "CRITICO": 3}
_ROTULO_NIVEL_OPERACIONAL = {"BAIXO": "VERDE", "MODERADO": "AMARELO", "ALTO": "LARANJA", "CRITICO": "VERMELHO"}


@dataclass(frozen=True)
class LimiaresAlertaHiperlocal:
    declive_encosta_pct: float = 25.0  # a partir daqui, o terreno e tratado como "encosta"
    chuva_critica_mm: float = 100.0  # acumulado em 72h que, sobre encosta, justifica o aviso de saturacao
    agua_proxima_m: float = 150.0  # distancia a corpo hidrico abaixo da qual ha aviso de transbordamento
    escore_enchente_agua: float = 50.0  # escore de enchente minimo para o aviso de corpo hidrico


@dataclass
class AlertaHiperlocal:
    region_id: str
    nivel_operacional: str
    mensagem_sms: str
    mensagem_detalhada: str
    fatos: list[str]
    usando_grafo_sintetico: bool
    terreno: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "region_id": self.region_id,
            "nivel_operacional": self.nivel_operacional,
            "mensagem_sms": self.mensagem_sms,
            "mensagem_detalhada": self.mensagem_detalhada,
            "fatos": self.fatos,
            "usando_grafo_sintetico": self.usando_grafo_sintetico,
            "terreno": self.terreno,
        }


# ---------------------------------------------------------------------------
# Leitura do terreno no ponto
# ---------------------------------------------------------------------------


def extrair_terreno_no(grafo: Any, no: str) -> dict[str, Any]:
    """
    Resume o terreno imediato de um no: a aresta adjacente (de entrada ou
    de saida) de MAIOR declividade define a encosta local. Retorna um
    dicionario vazio se nenhuma aresta adjacente tiver declividade
    calculada (por exemplo, quando a API de elevacao falhou) — o chamador
    entao omite a frase de encosta em vez de inventar um valor.
    """
    candidatas: list[dict[str, Any]] = []
    for _u, _v, dados in list(grafo.out_edges(no, data=True)) + list(grafo.in_edges(no, data=True)):
        if dados.get("declividade_pct") is not None and dados.get("aspecto_graus") is not None:
            candidatas.append(dados)

    if not candidatas:
        return {}

    mais_inclinada = max(candidatas, key=lambda d: d["declividade_pct"])
    declive_pct = float(mais_inclinada["declividade_pct"])
    return {
        "declividade_pct": declive_pct,
        "declividade_graus": round(math.degrees(math.atan(declive_pct / 100.0)), 0),
        "aspecto_graus": float(mais_inclinada["aspecto_graus"]),
        "aspecto_cardinal": orientacao_cardinal(float(mais_inclinada["aspecto_graus"])),
        "elevacao_m": grafo.nodes[no].get("elevacao_m"),
    }


def extrair_alagamento_no(grafo: Any, no: str) -> dict[str, Any]:
    """
    Suscetibilidade a alagamento do ponto (ver `anotar_suscetibilidade_alagamento`
    em aigis/route_resilience.py). Dicionario vazio = o no nao foi anotado, isto
    e, NADA foi avaliado — o que e diferente de {"suscetivel": False}, que
    significa "avaliado e nao suscetivel".
    """
    dados = grafo.nodes[no]
    if "suscetivel_alagamento" not in dados:
        return {}
    return {
        "suscetivel": bool(dados.get("suscetivel_alagamento")),
        "motivos": list(dados.get("motivos_alagamento") or []),
        "hand_m": dados.get("hand_m"),
        "dist_agua_m": dados.get("dist_agua_m"),
        "posicao_relativa_m": dados.get("posicao_relativa_m"),
    }


_NOME_CAUSA = {
    "alagamento": "alagamento",
    "deslizamento": "risco de deslizamento",
    "tempestade": "queda de arvores e postes",
}


def _descrever_causa(motivos: list[str]) -> str:
    return " e ".join(_NOME_CAUSA[m] for m in motivos if m in _NOME_CAUSA)


def nos_seguros_por_perimetro(grafo: Any, no_origem: str, fracao_raio: float = 0.8) -> list[str]:
    """
    Zona segura PADRAO quando nenhum abrigo predeterminado e informado: os
    nos da borda da malha analisada (a pelo menos `fracao_raio` da
    distancia maxima ao no de origem). E uma aproximacao de "conseguir
    sair do bairro"; para uso operacional, informe os abrigos reais da
    Defesa Civil local em vez de depender desse padrao.
    """
    origem = grafo.nodes[no_origem]
    distancias: dict[str, float] = {}
    for no, dados in grafo.nodes(data=True):
        if no == no_origem or dados.get("y") is None or dados.get("x") is None:
            continue
        distancias[no] = distancia_haversine_km(origem["y"], origem["x"], dados["y"], dados["x"])
    if not distancias:
        return []
    corte = max(distancias.values()) * fracao_raio
    return [no for no, d in distancias.items() if d >= corte]


# ---------------------------------------------------------------------------
# Distancia a corpo hidrico (opcional: so existe com OSMnx e rede)
# ---------------------------------------------------------------------------


def buscar_distancia_corpo_hidrico_m(region: Region, raio_m: float = 500.0) -> Optional[float]:
    """
    Distancia aproximada (m) do ponto ao corpo hidrico mapeado mais
    proximo no OpenStreetMap (rios, canais, lagos), ou None se OSMnx nao
    estiver disponivel, a consulta falhar ou nao houver agua mapeada no
    raio. None significa "nao sei" — NUNCA "nao ha agua por perto"; o
    motor de alerta simplesmente omite a frase de corpo hidrico nesse caso.
    """
    if not OSMNX_DISPONIVEL:
        return None
    try:  # pragma: no cover - exige rede e osmnx
        from shapely.geometry import Point
        from shapely.ops import nearest_points

        feicoes = ox.features_from_point(
            (region.latitude, region.longitude),
            tags={"natural": "water", "waterway": ["river", "stream", "canal", "drain"]},
            dist=raio_m,
        )
        if feicoes is None or feicoes.empty:
            return None
        ponto = Point(region.longitude, region.latitude)
        menor: Optional[float] = None
        for geometria in feicoes.geometry:
            if geometria is None or geometria.is_empty:
                continue
            mais_proximo = nearest_points(ponto, geometria)[1]
            d_km = distancia_haversine_km(region.latitude, region.longitude, mais_proximo.y, mais_proximo.x)
            if menor is None or d_km < menor:
                menor = d_km
        return round(menor * 1000.0, 0) if menor is not None else None
    except Exception as exc:  # noqa: BLE001 - qualquer falha de rede/parsing vira "nao sei"
        logger.warning("Consulta de corpos hidricos falhou para %s: %s", region.id, exc)
        return None


# ---------------------------------------------------------------------------
# Motor de regras
# ---------------------------------------------------------------------------


def _pior_nivel(trajetoria: dict[int, Any]) -> str:
    pior = "BAIXO"
    for avaliacao in trajetoria.values():
        if _ORDEM_NIVEL.get(avaliacao.nivel_geral, 0) > _ORDEM_NIVEL[pior]:
            pior = avaliacao.nivel_geral
    return pior


def _primeiro_horizonte_alto(trajetoria: dict[int, Any]) -> Optional[int]:
    for h in sorted(trajetoria.keys()):
        if _ORDEM_NIVEL.get(trajetoria[h].nivel_geral, 0) >= _ORDEM_NIVEL["ALTO"]:
            return h
    return None


def _maior_chuva_72h(trajetoria: dict[int, Any]) -> Optional[float]:
    valores = []
    for avaliacao in trajetoria.values():
        enchente = avaliacao.escores.get("enchente")
        if enchente is not None:
            mm = enchente.metricas.get("precipitacao_72h_mm")
            if mm is not None:
                valores.append(mm)
    return max(valores) if valores else None


def _escore_enchente_maximo(trajetoria: dict[int, Any]) -> float:
    escores = [a.escores["enchente"].escore for a in trajetoria.values() if "enchente" in a.escores]
    return max(escores) if escores else 0.0


def gerar_alerta_hiperlocal(
    region: Region,
    terreno: dict[str, Any],
    trajetoria: dict[int, Any],
    isolamento: Optional[ResultadoIsolamento] = None,
    distancia_agua_m: Optional[float] = None,
    alagamento_ponto: Optional[dict[str, Any]] = None,
    limiares: LimiaresAlertaHiperlocal = LimiaresAlertaHiperlocal(),
) -> Optional[AlertaHiperlocal]:
    """
    Gera o alerta hiperlocal de um ponto, ou None quando nao ha motivo
    real para alertar (supressao anti-fadiga: risco BAIXO em todos os
    horizontes e nenhum isolamento de rota previsto).

    `terreno` vem de `extrair_terreno_no` (dicionario vazio = sem dados de
    elevacao). `isolamento` vem de `calcular_tempo_para_isolamento`.
    """
    if not trajetoria:
        return None

    pior_nivel = _pior_nivel(trajetoria)
    sintetico = bool(isolamento.usando_grafo_sintetico) if isolamento is not None else False
    # Conclusoes de rota so valem com a malha viaria REAL. Uma grade sintetica
    # nao e um dado do mundo: "a rota sera cortada em +24h" derivado dela seria
    # uma afirmacao inventada, mesmo com ressalva no rodape (quem le so o SMS
    # age sobre ela). Com malha sintetica, o motor nao conclui nada sobre rotas.
    isola = (
        isolamento is not None and not sintetico and isolamento.horizonte_isolamento_horas is not None
    )

    if _ORDEM_NIVEL[pior_nivel] < _ORDEM_NIVEL["MODERADO"] and not isola:
        return None

    nivel_op = _ROTULO_NIVEL_OPERACIONAL[pior_nivel]
    chuva_mm = _maior_chuva_72h(trajetoria)
    fatos: list[str] = []
    fatos_sms: list[str] = []

    # Regra 1 — encosta: so quando ha declividade medida.
    em_encosta = bool(terreno) and terreno.get("declividade_pct", 0.0) >= limiares.declive_encosta_pct
    if terreno:
        graus = int(terreno["declividade_graus"])
        cardinal = terreno["aspecto_cardinal"]
        if em_encosta:
            frase = f"Encosta de {graus} graus voltada para o {cardinal}"
            fatos.append(frase + ".")
            fatos_sms.append(f"Encosta de {graus}° ao {cardinal}")
        else:
            fatos.append(f"Terreno de baixa declividade ({graus} graus): sem risco de escorregamento no ponto.")

    # Regra 2 — chuva acumulada sobre encosta.
    if em_encosta and chuva_mm is not None and chuva_mm >= limiares.chuva_critica_mm:
        fatos.append(
            f"Com acumulado previsto de {chuva_mm:.0f} mm em 72h, o solo saturado eleva o risco de "
            "escorregamento do talude."
        )
        fatos_sms.append(f"chuva prevista {chuva_mm:.0f} mm/72h")

    # Regra 3 — alagamento no proprio ponto (cota acima da drenagem / fundo de vale) e,
    # na falta dessa informacao, simples proximidade de corpo hidrico (se a distancia e conhecida).
    chuva_ativa = _escore_enchente_maximo(trajetoria) >= limiares.escore_enchente_agua
    frase_hand_emitida = False
    if alagamento_ponto and alagamento_ponto.get("suscetivel") and chuva_ativa:
        motivos_ponto = alagamento_ponto.get("motivos", [])
        dist = alagamento_ponto.get("dist_agua_m")
        hand = alagamento_ponto.get("hand_m")
        if "proximidade_agua_cota_baixa" in motivos_ponto and dist is not None and hand is not None:
            fatos.append(
                f"Ponto a cerca de {dist:.0f} m de corpo hidrico e apenas {max(0.0, hand):.0f} m acima dele: "
                "risco de alagamento."
            )
            fatos_sms.append(f"baixada a {dist:.0f} m de corpo hidrico, risco de alagamento")
            frase_hand_emitida = True
        posicao = alagamento_ponto.get("posicao_relativa_m")
        if "fundo_de_vale" in motivos_ponto and posicao is not None:
            fatos.append(
                f"Ponto em fundo de vale (cerca de {abs(posicao):.0f} m abaixo do entorno): "
                "a agua da chuva converge para ca."
            )
            if not frase_hand_emitida:
                fatos_sms.append("fundo de vale, risco de alagamento")
    if (
        not frase_hand_emitida
        and distancia_agua_m is not None
        and distancia_agua_m <= limiares.agua_proxima_m
        and chuva_ativa
    ):
        fatos.append(f"Corpo hidrico a cerca de {distancia_agua_m:.0f} m: risco de transbordamento.")
        fatos_sms.append(f"corpo hidrico a {distancia_agua_m:.0f} m")

    # Regra 4 — rota de saida. So com malha REAL; o nome da via sai do OpenStreetMap.
    # Esta regra NUNCA afirma que a rota esta livre: o melhor que ela diz e que esta analise
    # nao identificou corte, com o que foi e o que nao foi avaliado sobre alagamento.
    if isolamento is not None and sintetico:
        fatos.append("Analise de rota de saida indisponivel: malha viaria real (OpenStreetMap) nao carregada.")
    elif isolamento is not None and isolamento.malha_desconexa:
        fatos.append(
            "Analise de rota inconclusiva: o ponto nao se conecta a nenhuma zona segura na malha viaria "
            "carregada (ruas de mao unica ou recorte da malha). Isto nao e um achado de risco."
        )
    elif isolamento is not None:
        via = isolamento.nome_primeira_via_segura
        if isola:
            h = isolamento.horizonte_isolamento_horas
            quando = "ja inviavel agora" if h == 0 else f"deve ser cortada em ate +{h}h"
            causa = _descrever_causa(isolamento.motivos_isolamento)
            sufixo = f" ({causa})" if causa else ""
            if via:
                fatos.append(f"A rota de saida pela {via} {quando}{sufixo}. Evacue antes disso.")
                fatos_sms.append(f"rota pela {via} {quando}{sufixo}")
            else:
                fatos.append(f"A principal rota de saida {quando}{sufixo}. Evacue antes disso.")
                fatos_sms.append(f"rota de saida {quando}{sufixo}")
        else:
            alag = isolamento.analise_alagamento or {}
            if alag.get("executada") and alag.get("completa"):
                fatos.append(
                    "Nenhum corte da rota de saida identificado nas proximas 72h (estimativa por declividade, "
                    "cota e proximidade de agua; nao e garantia)."
                )
            elif alag.get("executada"):
                fatos.append(
                    "Nenhum corte da rota de saida identificado nas proximas 72h, mas o alagamento foi avaliado "
                    "so parcialmente (faltaram corpos hidricos mapeados ou relevo suficiente): nao e garantia."
                )
            else:
                fatos.append(
                    "Atencao: o alagamento da rota de saida nao foi avaliado (sem corpos hidricos mapeados nem "
                    "relevo suficiente na vizinhanca); a rota pode estar sujeita a alagamento nao detectado "
                    "por esta analise."
                )
                fatos_sms.append("alagamento da rota nao avaliado")

    # Regra 5 — janela critica de risco geral.
    h_alto = _primeiro_horizonte_alto(trajetoria)
    if h_alto is not None and not isola:
        quando = "agora" if h_alto == 0 else f"em ate +{h_alto}h"
        fatos.append(f"Risco geral atinge nivel ALTO ou superior {quando}.")

    cabecalho_sms = f"[A.I.GIS] {region.nome.split(',')[0].upper()} - ALERTA {nivel_op}."
    # Cada fragmento vira uma frase: inicial maiuscula (num SMS de emergencia,
    # "chuva prevista" solto apos um ponto le como erro de digitacao).
    frases_sms = [f[0].upper() + f[1:] for f in fatos_sms]
    corpo_sms = ". ".join(frases_sms) + "." if frases_sms else "Acompanhe a orientacao da Defesa Civil."
    mensagem_sms = f"{cabecalho_sms} {corpo_sms}"
    mensagem_detalhada = f"ALERTA {nivel_op} - {region.nome}\n" + "\n".join(f"- {f}" for f in fatos)

    return AlertaHiperlocal(
        region_id=region.id,
        nivel_operacional=nivel_op,
        mensagem_sms=mensagem_sms,
        mensagem_detalhada=mensagem_detalhada,
        fatos=fatos,
        usando_grafo_sintetico=sintetico,
        terreno=terreno,
    )
