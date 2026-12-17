"""
aigis/offline_engine.py

Dead-Network Resilience Protocol: persistencia local ultraleve + calculo de
risco sem conectividade.

### Estrategia

Enquanto ha conexao, o servidor monta um "bundle" por regiao
(`montar_bundle_offline`): um JSON compacto (poucos KB) com

  - `checkpoints`: o risco JA CALCULADO pelos modelos completos do servidor
    nos horizontes da linha do tempo preditiva (0, 12, 24, 48, 72h);
  - `curva_horaria`: precipitacao (mm/h), rajada (km/h) e temperatura de
    cada hora das proximas 12h;
  - `isolamento_horas` e `alerta_hiperlocal`, quando o modulo opcional de
    rotas esta disponivel;
  - `limiares`: os mesmos pontos de corte do servidor, para o dispositivo
    nao precisar embutir constantes proprias.

Sem conexao, `estimar_risco_offline` usa apenas o relogio do dispositivo:
interpola linearmente entre os checkpoints, le a intensidade da chuva na
hora corrente e calcula a contagem regressiva ate o isolamento da rota.

### Por que interpolar checkpoints em vez de portar as formulas

Portar as seis formulas de risco para o dispositivo criaria uma segunda
copia da matematica, que divergiria da do servidor com o tempo. Interpolar
os resultados do servidor reaproveita os modelos completos (inclusive o
percentil de vazao e a umidade do solo, que o dispositivo nao tem como
medir) e deixa no dispositivo so um calculo trivial. O custo e a fidelidade:
entre dois checkpoints a evolucao real pode nao ser linear. Por isso toda
saida marca `fidelidade = "reduzida"` e, passado o ultimo checkpoint, o
motor NAO extrapola: segura o ultimo valor e marca `expirado = True`.

### Pisos de seguranca por intensidade

A interpolacao poderia esconder uma rajada curta de chuva intensa que cai
entre dois checkpoints. Por isso, a intensidade da hora corrente impoe um
PISO ao nivel: chuva forte => ao menos MODERADO; muito forte => ao menos
ALTO (idem para rajadas de vento). O piso so sobe o nivel, nunca baixa.
Os limites sao padroes razoaveis de engenharia (ajustaveis em
LimiaresOffline), nao constantes normativas.

A versao em JavaScript (static/offline-engine.js) implementa exatamente
esta mesma logica; ambas sao validadas contra os mesmos vetores de teste
(tests/fixtures/offline_vectors.json) para impedir divergencia.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from aigis.config import Region, RiskThresholds

VERSAO_BUNDLE = 1
_ORDEM_NIVEL = {"BAIXO": 0, "MODERADO": 1, "ALTO": 2, "CRITICO": 3}
_NIVEL_POR_ORDEM = {v: k for k, v in _ORDEM_NIVEL.items()}


@dataclass(frozen=True)
class LimiaresOffline:
    chuva_forte_mm_h: float = 10.0
    chuva_muito_forte_mm_h: float = 25.0
    rajada_forte_kmh: float = 60.0
    rajada_muito_forte_kmh: float = 90.0
    isolamento_alerta_horas: float = 6.0  # alerta quando faltam <= 6h para o corte da rota


def montar_bundle_offline(
    region: Region,
    trajetoria: dict[int, Any],
    curva_horaria: list[dict[str, Any]],
    gerado_em: Optional[datetime] = None,
    isolamento_horas: Optional[int] = None,
    alerta_hiperlocal: Optional[dict[str, Any]] = None,
    limiares_risco: RiskThresholds = RiskThresholds(),
    limiares_offline: LimiaresOffline = LimiaresOffline(),
) -> dict[str, Any]:
    """Monta o JSON compacto que o dispositivo guarda para operar sem conexao."""
    instante = gerado_em or datetime.now(timezone.utc)
    checkpoints = []
    for h in sorted(trajetoria.keys()):
        avaliacao = trajetoria[h]
        checkpoints.append(
            {
                "h": h,
                "escore_composto": avaliacao.escore_composto,
                "nivel": avaliacao.nivel_geral,
                "ameacas": {tipo: score.escore for tipo, score in avaliacao.escores.items()},
            }
        )
    bundle: dict[str, Any] = {
        "versao": VERSAO_BUNDLE,
        "region_id": region.id,
        "region_nome": region.nome,
        "gerado_em": instante.isoformat(),
        "checkpoints": checkpoints,
        "curva_horaria": curva_horaria,
        "isolamento_horas": isolamento_horas,
        "alerta_hiperlocal": alerta_hiperlocal,
        "limiares": {
            "baixo_max": limiares_risco.baixo_max,
            "moderado_max": limiares_risco.moderado_max,
            "alto_max": limiares_risco.alto_max,
            "chuva_forte_mm_h": limiares_offline.chuva_forte_mm_h,
            "chuva_muito_forte_mm_h": limiares_offline.chuva_muito_forte_mm_h,
            "rajada_forte_kmh": limiares_offline.rajada_forte_kmh,
            "rajada_muito_forte_kmh": limiares_offline.rajada_muito_forte_kmh,
            "isolamento_alerta_horas": limiares_offline.isolamento_alerta_horas,
        },
    }
    return bundle


def _parse(iso: str) -> datetime:
    instante = datetime.fromisoformat(iso)
    return instante if instante.tzinfo else instante.replace(tzinfo=timezone.utc)


def _classificar(escore: float, lim: dict[str, float]) -> str:
    if escore <= lim["baixo_max"]:
        return "BAIXO"
    if escore <= lim["moderado_max"]:
        return "MODERADO"
    if escore <= lim["alto_max"]:
        return "ALTO"
    return "CRITICO"


def _interpolar(checkpoints: list[dict[str, Any]], horas: float, ler) -> float:
    """Interpolacao linear por partes; fora do intervalo, segura o extremo (nunca extrapola)."""
    if horas <= checkpoints[0]["h"]:
        return ler(checkpoints[0])
    for anterior, proximo in zip(checkpoints, checkpoints[1:]):
        if horas <= proximo["h"]:
            span = proximo["h"] - anterior["h"]
            fracao = (horas - anterior["h"]) / span if span > 0 else 0.0
            return ler(anterior) + (ler(proximo) - ler(anterior)) * fracao
    return ler(checkpoints[-1])


def estimar_risco_offline(bundle: dict[str, Any], agora: datetime) -> dict[str, Any]:
    """
    Estima o risco no instante `agora` (relogio do dispositivo) a partir de
    um bundle, sem nenhuma chamada de rede. Ver o docstring do modulo para
    o metodo e suas limitacoes.
    """
    lim = bundle["limiares"]
    checkpoints = sorted(bundle["checkpoints"], key=lambda c: c["h"])
    gerado = _parse(bundle["gerado_em"])
    agora = agora if agora.tzinfo else agora.replace(tzinfo=timezone.utc)

    decorrido_bruto = (agora - gerado).total_seconds() / 3600.0
    relogio_inconsistente = decorrido_bruto < 0  # relogio do dispositivo atras da geracao do bundle
    decorrido = max(0.0, decorrido_bruto)
    expirado = decorrido > checkpoints[-1]["h"]

    escore = _interpolar(checkpoints, decorrido, lambda c: c["escore_composto"])
    tipos = checkpoints[0]["ameacas"].keys()
    ameacas = {
        tipo: round(_interpolar(checkpoints, decorrido, lambda c, t=tipo: c["ameacas"].get(t, 0.0)), 1)
        for tipo in tipos
    }
    nivel_calculado = _classificar(escore, lim)

    # Intensidade da hora corrente: ponto da curva com t <= agora < t + 1h.
    intensidade: Optional[dict[str, Any]] = None
    for ponto in bundle.get("curva_horaria") or []:
        inicio = _parse(ponto["t"])
        if inicio <= agora < inicio + timedelta(hours=1):
            intensidade = {"precip_mm_h": ponto.get("precip_mm"), "vento_kmh": ponto.get("vento_kmh")}
            break

    piso = "BAIXO"
    if intensidade is not None:
        chuva = intensidade["precip_mm_h"]
        vento = intensidade["vento_kmh"]
        if (chuva is not None and chuva >= lim["chuva_muito_forte_mm_h"]) or (
            vento is not None and vento >= lim["rajada_muito_forte_kmh"]
        ):
            piso = "ALTO"
        elif (chuva is not None and chuva >= lim["chuva_forte_mm_h"]) or (
            vento is not None and vento >= lim["rajada_forte_kmh"]
        ):
            piso = "MODERADO"
    nivel = _NIVEL_POR_ORDEM[max(_ORDEM_NIVEL[nivel_calculado], _ORDEM_NIVEL[piso])]
    piso_aplicado = _ORDEM_NIVEL[piso] > _ORDEM_NIVEL[nivel_calculado]

    isolamento: Optional[dict[str, Any]] = None
    h_iso = bundle.get("isolamento_horas")
    if h_iso is not None:
        prazo = gerado + timedelta(hours=h_iso)
        restante = (prazo - agora).total_seconds() / 3600.0
        isolamento = {
            "horizonte_h": h_iso,
            "prazo": prazo.isoformat(),
            "restante_h": round(restante, 2),
            "encerrada": restante < 0,
        }

    janela_iso_critica = (
        isolamento is not None and 0 <= isolamento["restante_h"] <= lim["isolamento_alerta_horas"]
    )
    alerta = nivel in ("ALTO", "CRITICO") or janela_iso_critica

    return {
        "decorrido_h": round(decorrido, 2),
        "expirado": expirado,
        "relogio_inconsistente": relogio_inconsistente,
        "escore_composto": round(escore, 1),
        "nivel_calculado": nivel_calculado,
        "nivel": nivel,
        "piso_aplicado": piso_aplicado,
        "ameacas": ameacas,
        "intensidade": intensidade,
        "isolamento": isolamento,
        "alerta": alerta,
        "fidelidade": "reduzida",
    }
