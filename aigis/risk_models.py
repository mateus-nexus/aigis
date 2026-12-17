"""
Motor de risco do A.I.GIS.

Cada funcao neste modulo calcula um escore de 0 a 100 para um tipo
especifico de ameaca, com base em indicadores meteorologicos, hidrologicos
ou sismologicos reconhecidos. Nenhuma funcao depende de rede: recebem
apenas valores numericos ja extraidos pela camada de ingestao
(aigis/data_sources.py), o que torna este modulo inteiramente testavel de
forma isolada e deterministica.

Convencao adotada em todas as funcoes: quando um dado de entrada essencial
esta ausente (None), a funcao retorna um escore de 0.0 e sinaliza a
ausencia de dados atraves do campo `confiavel=False` no resultado, para que
o agregador saiba que aquele escore nao deve pesar tanto quanto um escore
calculado com dados completos.

Cada RiskScore carrega, alem do escore agregado e do texto de `detalhes`
(mantido por compatibilidade e para depuracao), um dicionario `metricas`
com os valores numericos individuais que compuseram o calculo, ja
arredondados a uma casa decimal. E esse dicionario estruturado — nao o
texto livre — que o painel web usa para desenhar os micro-cards e as
mini-barras de severidade de cada ameaca.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional


def _r1(valor: Optional[float]) -> Optional[float]:
    """Arredonda para uma casa decimal, preservando None. Uso em toda formatacao numerica exibida ao usuario."""
    return round(valor, 1) if valor is not None else None


@dataclass(frozen=True)
class RiskScore:
    """Resultado do calculo de risco de uma ameaca especifica."""

    tipo: str
    escore: float  # 0 a 100
    confiavel: bool
    detalhes: str
    metricas: dict[str, Optional[float]] = field(default_factory=dict)


def _clamp(valor: float, minimo: float = 0.0, maximo: float = 100.0) -> float:
    return max(minimo, min(maximo, valor))


def _escala_linear(valor: float, limite_inferior: float, limite_superior: float) -> float:
    """
    Mapeia `valor` linearmente para o intervalo 0-100, onde valores iguais
    ou abaixo de `limite_inferior` resultam em 0 e valores iguais ou acima
    de `limite_superior` resultam em 100.
    """
    if limite_superior <= limite_inferior:
        return 0.0
    proporcao = (valor - limite_inferior) / (limite_superior - limite_inferior)
    return _clamp(proporcao * 100.0)


# ---------------------------------------------------------------------------
# 1. Risco de enchente / inundacao
# ---------------------------------------------------------------------------

def calcular_risco_enchente(
    precipitacao_72h_mm: Optional[float],
    umidade_solo_0_1cm: Optional[float],
    umidade_solo_1_3cm: Optional[float],
    umidade_solo_3_9cm: Optional[float],
    vazao_percentil_historico: Optional[float],
) -> RiskScore:
    """
    Combina tres fatores:

    1. Volume de chuva previsto para as proximas 72h (quanto maior, maior o
       risco; usa-se 150mm/72h como referencia de saturacao de risco alto,
       valor tipico de alerta de chuva forte em ambiente tropical/urbano).
    2. Saturacao do solo nas camadas superficiais (solo ja saturado absorve
       menos agua adicional, elevando o risco de escoamento superficial).
    3. Percentil real da vazao do rio mais proximo dentro da distribuicao
       historica de 90 dias (ver aigis/data_sources.py, fetch_flood_snapshot).
    """
    componentes: list[float] = []
    pesos: list[float] = []
    dados_ausentes = False
    saturacao_media: Optional[float] = None

    if precipitacao_72h_mm is not None:
        componentes.append(_escala_linear(precipitacao_72h_mm, 20.0, 150.0))
        pesos.append(1.4)
    else:
        dados_ausentes = True

    camadas_solo = [
        v for v in (umidade_solo_0_1cm, umidade_solo_1_3cm, umidade_solo_3_9cm) if v is not None
    ]
    if camadas_solo:
        saturacao_media = sum(camadas_solo) / len(camadas_solo)
        # Umidade volumetrica do solo tipicamente varia de 0.05 (seco) a
        # 0.45-0.50 (saturado), dependendo do tipo de solo.
        componentes.append(_escala_linear(saturacao_media, 0.20, 0.45))
        pesos.append(1.0)
    else:
        dados_ausentes = True

    if vazao_percentil_historico is not None:
        componentes.append(_clamp(vazao_percentil_historico))
        pesos.append(0.8)
    else:
        dados_ausentes = True

    metricas = {
        "precipitacao_72h_mm": _r1(precipitacao_72h_mm),
        "saturacao_solo_pct": _r1(saturacao_media * 100) if saturacao_media is not None else None,
        "percentil_vazao_pct": _r1(vazao_percentil_historico),
    }

    if not componentes:
        return RiskScore(
            "enchente", 0.0, False,
            "Sem dados disponiveis das fontes de precipitacao, solo ou vazao.",
            metricas,
        )

    escore = sum(c * p for c, p in zip(componentes, pesos)) / sum(pesos)
    detalhes = (
        f"precipitacao_72h={metricas['precipitacao_72h_mm']}mm, "
        f"saturacao_solo_media={metricas['saturacao_solo_pct']}%, "
        f"percentil_vazao={metricas['percentil_vazao_pct']}%"
    )
    return RiskScore("enchente", round(escore, 1), not dados_ausentes, detalhes, metricas)


# ---------------------------------------------------------------------------
# 2. Risco de tempestade severa / ciclone
# ---------------------------------------------------------------------------

def calcular_risco_tempestade(
    rajada_vento_maxima_kmh: Optional[float],
    queda_pressao_24h_hpa: Optional[float],
    cape_maximo: Optional[float],
) -> RiskScore:
    """
    Combina tres indicadores classicos de meteorologia severa:

    1. Rajada de vento maxima prevista (referencia: 60km/h = tempestade
       forte; 120km/h = ciclone/furacao de categoria relevante).
    2. Taxa de queda da pressao atmosferica em 24h (quedas rapidas e
       acentuadas precedem sistemas de baixa pressao intensos; referencia:
       queda de 10 hPa em 24h e considerada significativa em meteorologia
       sinotica).
    3. CAPE (Energia Potencial Convectiva Disponivel), indicador direto do
       potencial de tempestades severas; valores acima de 2500 J/kg
       indicam ambiente altamente favoravel a tempestades severas.
    """
    componentes: list[float] = []
    pesos: list[float] = []
    dados_ausentes = False

    if rajada_vento_maxima_kmh is not None:
        componentes.append(_escala_linear(rajada_vento_maxima_kmh, 40.0, 150.0))
        pesos.append(1.3)
    else:
        dados_ausentes = True

    if queda_pressao_24h_hpa is not None:
        componentes.append(_escala_linear(queda_pressao_24h_hpa, 2.0, 15.0))
        pesos.append(1.0)
    else:
        dados_ausentes = True

    if cape_maximo is not None:
        componentes.append(_escala_linear(cape_maximo, 500.0, 3000.0))
        pesos.append(1.1)
    else:
        dados_ausentes = True

    metricas = {
        "rajada_vento_kmh": _r1(rajada_vento_maxima_kmh),
        "queda_pressao_hpa": _r1(queda_pressao_24h_hpa),
        "cape_max_jkg": _r1(cape_maximo),
    }

    if not componentes:
        return RiskScore(
            "tempestade", 0.0, False,
            "Sem dados disponiveis de vento, pressao ou CAPE.",
            metricas,
        )

    escore = sum(c * p for c, p in zip(componentes, pesos)) / sum(pesos)
    detalhes = (
        f"rajada_max={metricas['rajada_vento_kmh']}km/h, "
        f"queda_pressao_24h={metricas['queda_pressao_hpa']}hPa, cape_max={metricas['cape_max_jkg']}J/kg"
    )
    return RiskScore("tempestade", round(escore, 1), not dados_ausentes, detalhes, metricas)


# ---------------------------------------------------------------------------
# 3. Risco de onda de calor
# ---------------------------------------------------------------------------

def calcular_risco_onda_calor(
    temperatura_maxima_72h_c: Optional[float],
    percentil_90_historico_c: Optional[float],
    umidade_relativa_pct: Optional[float] = None,
) -> RiskScore:
    """
    Compara a temperatura maxima prevista com o percentil 90 historico da
    propria regiao (calculado sobre a mesma janela de 90 dias usada para as
    demais linhas de base). Quanto mais a previsao ultrapassa esse
    percentil, maior o escore. A umidade relativa, quando disponivel,
    amplifica levemente o risco (sensacao termica / estresse termico real
    sobre o corpo humano).
    """
    if temperatura_maxima_72h_c is None or percentil_90_historico_c is None:
        return RiskScore(
            "onda_de_calor", 0.0, False,
            "Sem temperatura prevista ou referencia historica (percentil 90) disponivel.",
            {
                "temperatura_max_c": _r1(temperatura_maxima_72h_c),
                "umidade_relativa_pct": _r1(umidade_relativa_pct),
            },
        )

    excedente = temperatura_maxima_72h_c - percentil_90_historico_c
    # Cada grau acima do percentil 90 historico soma 20 pontos de risco,
    # ate saturar em 100. Excedente negativo (mais fresco que o normal)
    # resulta em risco proximo de zero.
    escore = _escala_linear(excedente, 0.0, 5.0)

    if umidade_relativa_pct is not None and umidade_relativa_pct > 60.0:
        fator_umidade = 1.0 + min(0.25, (umidade_relativa_pct - 60.0) / 200.0)
        escore = _clamp(escore * fator_umidade)

    metricas = {
        "temperatura_max_c": _r1(temperatura_maxima_72h_c),
        "percentil_90_historico_c": _r1(percentil_90_historico_c),
        "excedente_p90_c": _r1(excedente),
        "umidade_relativa_pct": _r1(umidade_relativa_pct),
    }
    detalhes = (
        f"temp_max_72h={metricas['temperatura_max_c']}C, "
        f"p90_historico={metricas['percentil_90_historico_c']}C, umidade={metricas['umidade_relativa_pct']}%"
    )
    return RiskScore("onda_de_calor", round(escore, 1), True, detalhes, metricas)


# ---------------------------------------------------------------------------
# 4. Risco de seca (aproximacao de curto prazo do SPI)
# ---------------------------------------------------------------------------

def calcular_risco_seca(
    precipitacao_30d_mm: Optional[float],
    precipitacao_media_historica_30d_mm: Optional[float],
) -> RiskScore:
    """
    Aproxima o Indice de Precipitacao Padronizado (SPI) de curto prazo pelo
    deficit percentual de chuva acumulada em 30 dias em relacao a media
    historica do mesmo periodo do ano para a regiao. Um deficit de 100%
    (ausencia total de chuva onde normalmente choveria) e tratado como
    risco maximo.
    """
    if precipitacao_30d_mm is None or not precipitacao_media_historica_30d_mm:
        return RiskScore(
            "seca", 0.0, False,
            "Sem precipitacao acumulada de 30 dias ou media historica disponivel.",
            {"precipitacao_30d_mm": _r1(precipitacao_30d_mm)},
        )

    deficit_percentual = _clamp(
        ((precipitacao_media_historica_30d_mm - precipitacao_30d_mm)
         / precipitacao_media_historica_30d_mm) * 100.0,
        minimo=0.0,
        maximo=100.0,
    )
    escore = deficit_percentual
    metricas = {
        "precipitacao_30d_mm": _r1(precipitacao_30d_mm),
        "media_historica_30d_mm": _r1(precipitacao_media_historica_30d_mm),
        "deficit_pct": _r1(deficit_percentual),
    }
    detalhes = (
        f"precip_30d={metricas['precipitacao_30d_mm']}mm, "
        f"media_historica_30d={metricas['media_historica_30d_mm']}mm, "
        f"deficit={metricas['deficit_pct']}%"
    )
    return RiskScore("seca", round(escore, 1), True, detalhes, metricas)


# ---------------------------------------------------------------------------
# 5. Risco de incendio florestal (versao simplificada do FWI canadense)
# ---------------------------------------------------------------------------

def calcular_risco_incendio(
    temperatura_atual_c: Optional[float],
    umidade_relativa_pct: Optional[float],
    vento_kmh: Optional[float],
    precipitacao_30d_mm: Optional[float],
) -> RiskScore:
    """
    Versao simplificada, de proposito educacional/operacional, do Fire
    Weather Index canadense. Combina quatro fatores classicos de perigo de
    incendio: temperatura, umidade relativa (fator inverso), vento e
    deficit de chuva recente (combustivel seco).
    """
    componentes: list[float] = []
    dados_ausentes = False

    if temperatura_atual_c is not None:
        componentes.append(_escala_linear(temperatura_atual_c, 20.0, 42.0))
    else:
        dados_ausentes = True

    if umidade_relativa_pct is not None:
        # Umidade relativa baixa aumenta o risco: invertemos a escala.
        componentes.append(_escala_linear(100.0 - umidade_relativa_pct, 40.0, 85.0))
    else:
        dados_ausentes = True

    if vento_kmh is not None:
        componentes.append(_escala_linear(vento_kmh, 10.0, 60.0))
    else:
        dados_ausentes = True

    if precipitacao_30d_mm is not None:
        # Quanto menos chuva acumulada nos ultimos 30 dias, maior o risco.
        componentes.append(_escala_linear(40.0 - precipitacao_30d_mm, 0.0, 40.0))
    else:
        dados_ausentes = True

    metricas = {
        "temperatura_c": _r1(temperatura_atual_c),
        "umidade_relativa_pct": _r1(umidade_relativa_pct),
        "vento_kmh": _r1(vento_kmh),
        "precipitacao_30d_mm": _r1(precipitacao_30d_mm),
    }

    if not componentes:
        return RiskScore(
            "incendio", 0.0, False,
            "Sem dados suficientes de temperatura, umidade, vento ou chuva.",
            metricas,
        )

    escore = sum(componentes) / len(componentes)
    detalhes = (
        f"temp={metricas['temperatura_c']}C, umidade={metricas['umidade_relativa_pct']}%, "
        f"vento={metricas['vento_kmh']}km/h, precip_30d={metricas['precipitacao_30d_mm']}mm"
    )
    return RiskScore("incendio", round(escore, 1), not dados_ausentes, detalhes, metricas)


# ---------------------------------------------------------------------------
# 6. Risco de replica sismica (Lei de Omori-Utsu)
# ---------------------------------------------------------------------------

def calcular_risco_replica_sismica(
    magnitude_evento_principal: float,
    horas_desde_evento: float,
    distancia_km: float,
    janela_horas_min: float = 24.0,
    janela_horas_max: float = 72.0,
) -> RiskScore:
    """
    Estima a probabilidade relativa de uma replica significativa (magnitude
    igual ou superior a `magnitude_evento_principal - 1.0`, regra empirica
    conhecida como Lei de Bath) ocorrer dentro da janela de 24-72h a partir
    de agora, usando a Lei de Omori-Utsu para decaimento temporal da
    atividade sismica:

        n(t) = K / (t + c) ** p

    Onde K, c e p sao constantes empiricas tipicas da sismologia global
    (usamos valores de referencia da literatura: c=0.05 dias, p=1.0,
    K proporcional a energia liberada pelo evento principal, aproximada
    pela magnitude). Este modelo NAO preve o sismo inicial; ele estima a
    probabilidade relativa de replicas apos um evento ja detectado pelo
    USGS, o que e cientificamente consolidado e amplamente usado por
    servicos sismologicos nacionais.

    Eventos distantes (fora do raio de influencia tipico de replicas, que
    escala com a magnitude) ou muito antigos (fora da janela de 72h) tem
    escore reduzido ou nulo.
    """
    metricas_base = {
        "magnitude_principal": _r1(magnitude_evento_principal),
        "horas_desde_evento": _r1(horas_desde_evento),
        "distancia_km": _r1(distancia_km),
    }

    if magnitude_evento_principal < 4.5:
        return RiskScore(
            "sismo_replica", 0.0, True,
            f"Magnitude do evento principal ({metricas_base['magnitude_principal']}) abaixo do limiar "
            "de relevancia para geracao de replicas significativas.",
            metricas_base,
        )

    raio_influencia_km = 10.0 ** (0.5 * magnitude_evento_principal - 1.8)
    if distancia_km > max(50.0, raio_influencia_km * 3.0):
        return RiskScore(
            "sismo_replica", 0.0, True,
            f"Regiao a {metricas_base['distancia_km']}km, fora do raio tipico de replicas "
            f"({_r1(raio_influencia_km)}km) para magnitude {metricas_base['magnitude_principal']}.",
            {**metricas_base, "raio_influencia_km": _r1(raio_influencia_km)},
        )

    dias_desde_evento = max(0.0, horas_desde_evento / 24.0)
    dias_janela_min = janela_horas_min / 24.0
    dias_janela_max = janela_horas_max / 24.0

    c = 0.05
    p = 1.0
    k_relativo = 2.0 ** (magnitude_evento_principal - 4.5)

    def taxa_omori(t_dias: float) -> float:
        return k_relativo / ((t_dias + c) ** p)

    # Integral (soma discreta) da taxa de Omori dentro da janela de 24-72h
    # a partir de agora, normalizada por um valor de referencia empirico
    # para converter a taxa relativa em um escore de 0 a 100.
    passos = 20
    delta = (dias_janela_max - dias_janela_min) / passos
    atividade_esperada = 0.0
    for indice in range(passos):
        t = dias_desde_evento + dias_janela_min + indice * delta
        atividade_esperada += taxa_omori(t) * delta

    fator_distancia = _clamp(1.0 - (distancia_km / max(1.0, raio_influencia_km * 3.0)), 0.0, 1.0)
    escore = _escala_linear(atividade_esperada * fator_distancia, 0.0, 3.0)

    metricas = {**metricas_base, "raio_influencia_km": _r1(raio_influencia_km)}
    detalhes = (
        f"magnitude_principal={metricas['magnitude_principal']}, "
        f"horas_desde_evento={metricas['horas_desde_evento']}, distancia={metricas['distancia_km']}km, "
        f"raio_influencia={metricas['raio_influencia_km']}km"
    )
    return RiskScore("sismo_replica", round(escore, 1), True, detalhes, metricas)
