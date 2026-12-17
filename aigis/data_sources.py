"""
Camada de ingestao de dados do A.I.GIS.

Responsavel por buscar, normalizar e proteger contra falhas os dados vindos
das fontes publicas externas:

    - Open-Meteo Forecast API: temperatura, vento, rajadas, pressao,
      umidade relativa, CAPE, precipitacao horaria e umidade do solo em
      quatro camadas (tempo real e previsao ate 72h).
    - Open-Meteo Flood API: vazao diaria de rios (modelo GloFAS).
    - USGS Earthquake Feed: sismos globais recentes, em GeoJSON.

Todas as funcoes desta camada:
    1. Nunca lancam excecao para o restante do sistema em caso de falha de
       rede ou de resposta invalida; em vez disso, retornam None ou uma
       estrutura vazia e registram o erro via logging.
    2. Aplicam timeout explicito em toda chamada de rede.
    3. Sao independentes entre si: a falha de uma fonte nao impede o
       calculo de risco com base nas fontes restantes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import requests

from aigis.config import DataSourceEndpoints, Region
from aigis.geo_utils import distancia_haversine_km

logger = logging.getLogger("aigis.data_sources")

REQUEST_TIMEOUT_SECONDS = 15


@dataclass
class WeatherSnapshot:
    """Resultado normalizado da previsao meteorologica e do solo para uma regiao."""

    region_id: str
    obtido_em: datetime

    precipitacao_acumulada_72h_mm: Optional[float]
    temperatura_maxima_72h_c: Optional[float]
    temperatura_atual_c: Optional[float]
    umidade_relativa_atual_pct: Optional[float]
    rajada_vento_maxima_72h_kmh: Optional[float]
    pressao_atual_hpa: Optional[float]
    queda_pressao_24h_hpa: Optional[float]
    cape_maximo_72h: Optional[float]

    umidade_solo_0_1cm: Optional[float]
    umidade_solo_1_3cm: Optional[float]
    umidade_solo_3_9cm: Optional[float]
    umidade_solo_9_27cm: Optional[float]

    precipitacao_acumulada_30d_mm: Optional[float]

    # Linhas de base historicas, aproximadas a partir da propria janela de
    # 90 dias retornada pela API (nao substituem uma climatologia oficial
    # de decadas, mas fornecem uma referencia real e atualizada em vez de
    # um valor fixo arbitrario).
    temperatura_percentil_90_historico_c: Optional[float]
    precipitacao_media_historica_30d_mm: Optional[float]

    fonte_disponivel: bool = True


@dataclass
class FloodSnapshot:
    region_id: str
    obtido_em: datetime
    vazao_atual_m3s: Optional[float]
    vazao_percentil_historico: Optional[float]
    fonte_disponivel: bool = True


@dataclass
class SeismicEvent:
    id: str
    magnitude: float
    latitude: float
    longitude: float
    profundidade_km: float
    ocorrido_em: datetime
    local_descricao: str
    distancia_km_da_regiao: float


def _safe_get(url: str, params: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Executa um GET protegido contra falhas de rede, timeout e JSON invalido."""
    try:
        response = requests.get(url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        logger.warning("Falha de rede ao consultar %s: %s", url, exc)
        return None
    except ValueError as exc:
        logger.warning("Resposta invalida (JSON) de %s: %s", url, exc)
        return None


@dataclass
class GeocodingMatch:
    """Resultado de uma busca de geocodificacao (nome de local -> coordenadas)."""

    nome: str
    latitude: float
    longitude: float
    pais: str
    regiao_admin: str
    populacao_estimada: int
    fuso_horario: str


def geocodificar_local(consulta: str, max_resultados: int = 5) -> list[GeocodingMatch]:
    """
    Resolve um nome de local (cidade, regiao) em coordenadas geograficas
    precisas usando a API publica de geocodificacao da Open-Meteo. Usada
    pela API do sistema ao cadastrar uma nova regiao a partir do nome, para
    eliminar erros geograficos de digitacao manual de latitude/longitude.
    """
    params = {"name": consulta, "count": max_resultados, "language": "pt", "format": "json"}
    data = _safe_get(DataSourceEndpoints.OPEN_METEO_GEOCODING, params)
    if not data or "results" not in data:
        return []

    resultados: list[GeocodingMatch] = []
    for item in data["results"]:
        try:
            resultados.append(
                GeocodingMatch(
                    nome=str(item.get("name", consulta)),
                    latitude=float(item["latitude"]),
                    longitude=float(item["longitude"]),
                    pais=str(item.get("country_code", item.get("country", ""))),
                    regiao_admin=str(item.get("admin1", "")),
                    populacao_estimada=int(item.get("population") or 0),
                    fuso_horario=str(item.get("timezone", "")),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.debug("Resultado de geocodificacao descartado por dado incompleto: %s", exc)
            continue
    return resultados


def _buscar_previsao_bruta(region: Region, forecast_days: int = 7) -> Optional[dict[str, Any]]:
    """
    Chamada de rede compartilhada por fetch_weather_snapshot (janela "agora")
    e fetch_weather_horizons (linha do tempo preditiva com varios
    horizontes). `forecast_days` e parametrizavel porque a linha do tempo
    precisa enxergar mais a frente (ate 72h de horizonte + 72h de janela de
    risco a partir dali = ate 6 dias) do que a avaliacao normal de "agora"
    (que precisa so dos proximos ~4 dias).
    """
    params = {
        "latitude": region.latitude,
        "longitude": region.longitude,
        "current": ",".join(
            [
                "temperature_2m",
                "relative_humidity_2m",
                "precipitation",
                "surface_pressure",
                "wind_gusts_10m",
            ]
        ),
        "hourly": ",".join(
            [
                "temperature_2m",
                "relative_humidity_2m",
                "precipitation",
                "surface_pressure",
                "wind_gusts_10m",
                "cape",
                "soil_moisture_0_to_1cm",
                "soil_moisture_1_to_3cm",
                "soil_moisture_3_to_9cm",
                "soil_moisture_9_to_27cm",
            ]
        ),
        "past_days": 90,
        "forecast_days": forecast_days,
        "timezone": "UTC",
    }
    if DataSourceEndpoints.OPEN_METEO_API_KEY:
        params["apikey"] = DataSourceEndpoints.OPEN_METEO_API_KEY
    return _safe_get(DataSourceEndpoints.OPEN_METEO_FORECAST, params)


def _snapshot_vazio(region_id: str, obtido_em: datetime) -> WeatherSnapshot:
    return WeatherSnapshot(
        region_id=region_id,
        obtido_em=obtido_em,
        precipitacao_acumulada_72h_mm=None,
        temperatura_maxima_72h_c=None,
        temperatura_atual_c=None,
        umidade_relativa_atual_pct=None,
        rajada_vento_maxima_72h_kmh=None,
        pressao_atual_hpa=None,
        queda_pressao_24h_hpa=None,
        cape_maximo_72h=None,
        umidade_solo_0_1cm=None,
        umidade_solo_1_3cm=None,
        umidade_solo_3_9cm=None,
        umidade_solo_9_27cm=None,
        precipitacao_acumulada_30d_mm=None,
        temperatura_percentil_90_historico_c=None,
        precipitacao_media_historica_30d_mm=None,
        fonte_disponivel=False,
    )


def _slice(hourly: dict[str, Any], chave: str, inicio: int, fim: int) -> list[float]:
    valores = hourly.get(chave, [])[max(0, inicio):max(0, fim)]
    return [v for v in valores if v is not None]


def _calcular_baseline_historico(
    hourly: dict[str, Any], indice_agora: int
) -> tuple[Optional[float], Optional[float]]:
    """
    Calcula as duas linhas de base historicas (percentil 90 de temperatura
    e media de precipitacao em janelas de 30 dias) a partir dos 90 dias que
    antecedem "agora". Sao propriedades do passado, portanto identicas para
    "agora" e para qualquer horizonte futuro da linha do tempo preditiva.
    """
    indice_90d_atras = max(0, indice_agora - 24 * 90)
    precip_90d = _slice(hourly, "precipitation", indice_90d_atras, indice_agora)
    temp_90d = _slice(hourly, "temperature_2m", indice_90d_atras, indice_agora)

    percentil_90_temp = _percentil(temp_90d, 90.0) if temp_90d else None

    media_precip_30d = None
    if precip_90d:
        horas_por_bloco = 24 * 30
        blocos = [
            precip_90d[i : i + horas_por_bloco]
            for i in range(0, len(precip_90d), horas_por_bloco)
        ]
        somas_blocos = [sum(bloco) for bloco in blocos if bloco]
        if somas_blocos:
            media_precip_30d = sum(somas_blocos) / len(somas_blocos)

    return percentil_90_temp, media_precip_30d


def _montar_snapshot_para_indice(
    hourly: dict[str, Any],
    indice_base: int,
    region_id: str,
    obtido_em: datetime,
    percentil_90_historico: Optional[float],
    media_precip_30d: Optional[float],
    precip_30d_mm: Optional[float],
) -> WeatherSnapshot:
    """
    Constroi um WeatherSnapshot a partir de uma janela de 72h que comeca em
    `indice_base` na serie horaria. Usada tanto para "agora" (indice_base =
    indice do instante atual) quanto para cada horizonte futuro da linha do
    tempo preditiva (indice_base = indice atual + N horas), o que garante
    que os dois caminhos usem exatamente a mesma logica de agregacao.
    """
    indice_fim = indice_base + 73
    indice_24h_antes = indice_base - 24

    precip_janela = _slice(hourly, "precipitation", indice_base, indice_fim)
    temp_janela = _slice(hourly, "temperature_2m", indice_base, indice_fim)
    vento_janela = _slice(hourly, "wind_gusts_10m", indice_base, indice_fim)
    cape_janela = _slice(hourly, "cape", indice_base, indice_fim)
    pressao_janela = _slice(hourly, "surface_pressure", indice_24h_antes, indice_base + 1)

    temp_no_ponto = _slice(hourly, "temperature_2m", indice_base, indice_base + 1)
    umidade_no_ponto = _slice(hourly, "relative_humidity_2m", indice_base, indice_base + 1)
    solo_0_1 = _slice(hourly, "soil_moisture_0_to_1cm", indice_base, indice_base + 1)
    solo_1_3 = _slice(hourly, "soil_moisture_1_to_3cm", indice_base, indice_base + 1)
    solo_3_9 = _slice(hourly, "soil_moisture_3_to_9cm", indice_base, indice_base + 1)
    solo_9_27 = _slice(hourly, "soil_moisture_9_to_27cm", indice_base, indice_base + 1)

    pressao_no_ponto = pressao_janela[-1] if pressao_janela else None
    pressao_24h_antes_valor = pressao_janela[0] if pressao_janela else None
    queda_pressao = (
        (pressao_24h_antes_valor - pressao_no_ponto)
        if (pressao_no_ponto is not None and pressao_24h_antes_valor is not None)
        else None
    )

    # A janela so e considerada "com fonte disponivel" se conseguimos pelo
    # menos o ponto de partida (temperatura no instante `indice_base`) e a
    # soma de precipitacao da janela de 72h — os dois insumos mais usados
    # pelos seis modelos de risco. Antes, este campo era sempre True, o que
    # escondia o caso em que a serie horaria retornada pela API nao cobria
    # o horizonte solicitado (ver fetch_weather_horizons).
    fonte_disponivel = bool(temp_no_ponto) and bool(precip_janela)
    if not fonte_disponivel:
        logger.warning(
            "Janela de dados incompleta para indice_base=%s (regiao=%s): "
            "temperatura_no_ponto=%s, precipitacao_na_janela=%s horas validas.",
            indice_base, region_id, bool(temp_no_ponto), len(precip_janela),
        )

    return WeatherSnapshot(
        region_id=region_id,
        obtido_em=obtido_em,
        precipitacao_acumulada_72h_mm=sum(precip_janela) if precip_janela else None,
        temperatura_maxima_72h_c=max(temp_janela) if temp_janela else None,
        temperatura_atual_c=temp_no_ponto[0] if temp_no_ponto else None,
        umidade_relativa_atual_pct=umidade_no_ponto[0] if umidade_no_ponto else None,
        rajada_vento_maxima_72h_kmh=max(vento_janela) if vento_janela else None,
        pressao_atual_hpa=pressao_no_ponto,
        queda_pressao_24h_hpa=queda_pressao,
        cape_maximo_72h=max(cape_janela) if cape_janela else None,
        umidade_solo_0_1cm=solo_0_1[0] if solo_0_1 else None,
        umidade_solo_1_3cm=solo_1_3[0] if solo_1_3 else None,
        umidade_solo_3_9cm=solo_3_9[0] if solo_3_9 else None,
        umidade_solo_9_27cm=solo_9_27[0] if solo_9_27 else None,
        precipitacao_acumulada_30d_mm=precip_30d_mm,
        temperatura_percentil_90_historico_c=percentil_90_historico,
        precipitacao_media_historica_30d_mm=media_precip_30d,
        fonte_disponivel=fonte_disponivel,
    )


def fetch_weather_snapshot(region: Region) -> WeatherSnapshot:
    """
    Busca, em uma unica chamada, previsao horaria de ~72h e um historico de
    90 dias (temperatura e precipitacao), alem da umidade do solo em tempo
    real, para a regiao informada.
    """
    now = datetime.now(timezone.utc)
    data = _buscar_previsao_bruta(region, forecast_days=4)
    if not data or "hourly" not in data:
        return _snapshot_vazio(region.id, now)

    hourly = data["hourly"]
    timestamps: list[str] = hourly.get("time", [])
    indice_agora = _localizar_indice_mais_proximo(timestamps, now)

    percentil_90_historico, media_precip_30d = _calcular_baseline_historico(hourly, indice_agora)
    indice_30d_atras = max(0, indice_agora - 24 * 30)
    precip_30d = _slice(hourly, "precipitation", indice_30d_atras, indice_agora)
    precip_30d_total = sum(precip_30d) if precip_30d else None

    snapshot = _montar_snapshot_para_indice(
        hourly, indice_agora, region.id, now,
        percentil_90_historico, media_precip_30d, precip_30d_total,
    )

    # A Open-Meteo tambem expoe um bloco "current", com a observacao/nowcast
    # mais recente (tipicamente atualizado a cada 15 minutos), mais precisa
    # para o instante presente do que a aproximacao pelo indice horario mais
    # proximo. So se aplica ao instante "agora" — nao existe "current" para
    # horizontes futuros, entao fetch_weather_horizons nao usa este bloco.
    observacao_atual = data.get("current") or {}
    if observacao_atual:
        snapshot.temperatura_atual_c = observacao_atual.get("temperature_2m", snapshot.temperatura_atual_c)
        snapshot.umidade_relativa_atual_pct = observacao_atual.get(
            "relative_humidity_2m", snapshot.umidade_relativa_atual_pct
        )
        snapshot.pressao_atual_hpa = observacao_atual.get("surface_pressure", snapshot.pressao_atual_hpa)

    return snapshot


def fetch_weather_horizons(
    region: Region, horas: tuple[int, ...] = (0, 12, 24, 48, 72)
) -> Optional[dict[int, WeatherSnapshot]]:
    """
    Linha do tempo preditiva: busca uma unica serie horaria estendida e
    produz, para cada horizonte em `horas` (0 = agora), um WeatherSnapshot
    equivalente ao que o sistema calcularia "agora" se o relogio estivesse
    adiantado em h horas — a mesma janela de 72h a frente usada na
    avaliacao normal, so que deslocada para comecar h horas no futuro.

    As linhas de base historicas (percentil 90 de temperatura, media de
    precipitacao de 30 dias) sao propriedades do passado e por isso
    permanecem identicas em todos os horizontes; so a janela de previsao
    em si se desloca.

    Retorna None se a fonte de dados estiver indisponivel.
    """
    now = datetime.now(timezone.utc)
    maior_horizonte = max(horas) if horas else 0
    # A janela de cada horizonte precisa de 72h adicionais a frente dele
    # proprio (indice_base + 73), entao o forecast precisa cobrir pelo
    # menos maior_horizonte + 73 horas. Pedimos sempre o maximo documentado
    # pela Open-Meteo (16 dias) em vez de calcular "o minimo necessario":
    # o calculo minimo anterior (poucos dias de folga) se mostrou fragil na
    # pratica — a API nem sempre devolve hourly com o mesmo alcance para
    # todas as variaveis solicitadas (algumas, como umidade do solo e CAPE,
    # podem ter cobertura de previsao mais curta que temperatura/precipitacao
    # dependendo do modelo usado no blend "best_match" padrao). Pedir o
    # maximo elimina essa fragilidade sem custo adicional (e a mesma unica
    # chamada de rede de qualquer forma).
    forecast_days = 16
    data = _buscar_previsao_bruta(region, forecast_days=forecast_days)
    if not data or "hourly" not in data:
        return None

    hourly = data["hourly"]
    timestamps: list[str] = hourly.get("time", [])
    indice_agora = _localizar_indice_mais_proximo(timestamps, now)

    # Verificacao defensiva: se mesmo com forecast_days=16 a serie horaria
    # retornada nao cobre o horizonte mais distante solicitado, registra um
    # aviso claro (em vez de deixar o sintoma aparecer so como "cobertura
    # de dados 0%" no painel, sem pista da causa).
    horas_necessarias = indice_agora + maior_horizonte + 73
    if len(timestamps) < horas_necessarias:
        logger.warning(
            "Serie horaria da regiao %s tem %d horas, mas o horizonte de +%dh precisaria "
            "de %d horas (indice_agora=%d). A Open-Meteo pode ter retornado menos dias de "
            "previsao do que o solicitado (forecast_days=%d) para uma ou mais variaveis.",
            region.id, len(timestamps), maior_horizonte, horas_necessarias, indice_agora, forecast_days,
        )

    percentil_90_historico, media_precip_30d = _calcular_baseline_historico(hourly, indice_agora)
    indice_30d_atras = max(0, indice_agora - 24 * 30)
    precip_30d = _slice(hourly, "precipitation", indice_30d_atras, indice_agora)
    precip_30d_total = sum(precip_30d) if precip_30d else None

    resultado: dict[int, WeatherSnapshot] = {}
    for h in horas:
        indice_base = indice_agora + h
        resultado[h] = _montar_snapshot_para_indice(
            hourly, indice_base, region.id, now + timedelta(hours=h),
            percentil_90_historico, media_precip_30d, precip_30d_total,
        )
    return resultado


def _percentil(valores: list[float], percentil: float) -> float:
    """Calcula um percentil por interpolacao linear, sem dependencias externas."""
    if not valores:
        return 0.0
    dados = sorted(valores)
    posicao = (percentil / 100.0) * (len(dados) - 1)
    indice_inferior = int(posicao)
    indice_superior = min(indice_inferior + 1, len(dados) - 1)
    fracao = posicao - indice_inferior
    return dados[indice_inferior] + (dados[indice_superior] - dados[indice_inferior]) * fracao


def _localizar_indice_mais_proximo(timestamps: list[str], agora: datetime) -> int:
    """Retorna o indice do timestamp horario mais proximo do instante atual."""
    if not timestamps:
        return 0
    melhor_indice = 0
    melhor_diferenca = None
    for indice, valor in enumerate(timestamps):
        try:
            instante = datetime.fromisoformat(valor).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        diferenca = abs((instante - agora).total_seconds())
        if melhor_diferenca is None or diferenca < melhor_diferenca:
            melhor_diferenca = diferenca
            melhor_indice = indice
    return melhor_indice


def fetch_flood_snapshot(region: Region) -> FloodSnapshot:
    """
    Busca a vazao diaria do rio mais proximo da regiao (modelo GloFAS via
    Open-Meteo Flood API): historico dos ultimos 90 dias e previsao para os
    proximos 4 dias, na mesma chamada.

    O percentil de risco e calculado como o percentil real da vazao maxima
    prevista dentro da distribuicao historica de 90 dias observada para o
    mesmo ponto (percentual de dias historicos com vazao igual ou menor),
    em vez de uma razao aproximada entre vazao futura e atual. Isso torna o
    indicador comparavel ao conceito hidrologico usual de "vazao acima do
    percentil X do periodo recente", mais assertivo do que uma heuristica
    de tendencia.
    """
    now = datetime.now(timezone.utc)
    params = {
        "latitude": region.latitude,
        "longitude": region.longitude,
        "daily": "river_discharge",
        "past_days": 90,
        "forecast_days": 4,
    }
    data = _safe_get(DataSourceEndpoints.OPEN_METEO_FLOOD, params)
    if not data or "daily" not in data:
        return FloodSnapshot(
            region_id=region.id,
            obtido_em=now,
            vazao_atual_m3s=None,
            vazao_percentil_historico=None,
            fonte_disponivel=False,
        )

    datas: list[str] = data["daily"].get("time", [])
    vazoes: list[Optional[float]] = data["daily"].get("river_discharge", [])
    if not datas or not vazoes:
        return FloodSnapshot(
            region_id=region.id,
            obtido_em=now,
            vazao_atual_m3s=None,
            vazao_percentil_historico=None,
            fonte_disponivel=False,
        )

    indice_hoje = _localizar_indice_data_mais_proxima(datas, now)
    historico = [v for v in vazoes[:indice_hoje] if v is not None]
    previsao = [v for v in vazoes[indice_hoje: indice_hoje + 4] if v is not None]

    if not previsao:
        return FloodSnapshot(
            region_id=region.id,
            obtido_em=now,
            vazao_atual_m3s=None,
            vazao_percentil_historico=None,
            fonte_disponivel=False,
        )

    vazao_atual = previsao[0]
    vazao_maxima_prevista = max(previsao)

    if historico:
        percentil = _percentil_rank(historico, vazao_maxima_prevista)
    else:
        # Sem historico suficiente (fonte pode nao retorna-lo para todo
        # ponto do globo): recorre a heuristica de tendencia anterior como
        # segunda linha de defesa, para nao deixar o indicador vazio.
        percentil = (
            min(100.0, (vazao_maxima_prevista / vazao_atual) * 50.0) if vazao_atual > 0 else 50.0
        )

    return FloodSnapshot(
        region_id=region.id,
        obtido_em=now,
        vazao_atual_m3s=vazao_atual,
        vazao_percentil_historico=round(percentil, 1),
        fonte_disponivel=True,
    )


def _localizar_indice_data_mais_proxima(datas: list[str], agora: datetime) -> int:
    """Retorna o indice da primeira data (formato AAAA-MM-DD) igual ou posterior a hoje."""
    hoje = agora.date()
    for indice, valor in enumerate(datas):
        try:
            data_item = datetime.strptime(valor, "%Y-%m-%d").date()
        except ValueError:
            continue
        if data_item >= hoje:
            return indice
    return max(0, len(datas) - 1)


def _percentil_rank(historico: list[float], valor: float) -> float:
    """Percentual dos valores historicos que sao menores ou iguais a `valor`."""
    if not historico:
        return 50.0
    contagem = sum(1 for v in historico if v <= valor)
    return 100.0 * contagem / len(historico)


def fetch_recent_seismic_events(
    region: Region, raio_km: float = 500.0
) -> list[SeismicEvent]:
    """
    Busca sismos ocorridos nas ultimas 24h dentro de um raio da regiao,
    a partir do feed publico do USGS. Usado pelo modelo de risco de replica
    (aftershock), nao para prever o sismo inicial.
    """
    data = _safe_get(DataSourceEndpoints.USGS_EARTHQUAKES_DAY, params={})
    if not data or "features" not in data:
        return []

    eventos: list[SeismicEvent] = []
    for feature in data["features"]:
        try:
            propriedades = feature["properties"]
            coordenadas = feature["geometry"]["coordinates"]
            lon, lat, profundidade = coordenadas[0], coordenadas[1], coordenadas[2]
            magnitude = propriedades.get("mag")
            if magnitude is None:
                continue
            distancia = distancia_haversine_km(
                region.latitude, region.longitude, lat, lon
            )
            if distancia > raio_km:
                continue
            ocorrido_em = datetime.fromtimestamp(
                propriedades["time"] / 1000.0, tz=timezone.utc
            )
            eventos.append(
                SeismicEvent(
                    id=str(feature.get("id", "")),
                    magnitude=float(magnitude),
                    latitude=lat,
                    longitude=lon,
                    profundidade_km=float(profundidade),
                    ocorrido_em=ocorrido_em,
                    local_descricao=str(propriedades.get("place", "")),
                    distancia_km_da_regiao=distancia,
                )
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            logger.debug("Evento sismico descartado por dado incompleto: %s", exc)
            continue

    eventos.sort(key=lambda e: e.magnitude, reverse=True)
    return eventos


# ---------------------------------------------------------------------------
# Curva horaria compacta para o modo offline (Dead-Network Resilience)
# ---------------------------------------------------------------------------


def _indice_hora_corrente(timestamps: list[str], agora: datetime) -> int:
    """
    Indice da ULTIMA hora cheia que ja comecou (timestamp <= agora). Difere de
    `_localizar_indice_mais_proximo`, que arredonda para a hora mais proxima:
    as 14h40 aquela devolve 15h00, e uma curva comecando as 15h deixaria o
    relogio do dispositivo sem nenhum ponto cobrindo "agora" (14h-15h).
    """
    melhor = 0
    for indice, valor in enumerate(timestamps):
        try:
            instante = datetime.fromisoformat(valor).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if instante <= agora:
            melhor = indice
        else:
            break
    return melhor


def compactar_curva_horaria(hourly: dict[str, Any], indice_inicio: int, horas: int) -> list[dict[str, Any]]:
    """
    Reduz a serie horaria da Open-Meteo a `horas` pontos (um por hora, a
    partir de `indice_inicio`) com apenas o que o modo offline usa:
    precipitacao (mm na hora), rajada de vento (km/h) e temperatura (C).
    Cada ponto cobre o intervalo [t, t+1h). Valores ausentes ficam None
    ("nao sei"), nunca 0 — o motor offline trata None como desconhecido.
    Funcao pura (sem rede): testavel com series sinteticas.
    """
    tempos = hourly.get("time", [])
    precip = hourly.get("precipitation", [])
    vento = hourly.get("wind_gusts_10m", [])
    temp = hourly.get("temperature_2m", [])

    def valor(serie: list[Any], i: int) -> Optional[float]:
        if i < len(serie) and serie[i] is not None:
            return round(float(serie[i]), 1)
        return None

    pontos: list[dict[str, Any]] = []
    for i in range(indice_inicio, min(indice_inicio + horas, len(tempos))):
        instante = datetime.fromisoformat(tempos[i]).replace(tzinfo=timezone.utc)
        pontos.append(
            {
                "t": instante.isoformat(),
                "precip_mm": valor(precip, i),
                "vento_kmh": valor(vento, i),
                "temp_c": valor(temp, i),
            }
        )
    return pontos


def fetch_curva_offline(region: Region, horas: int = 12) -> Optional[list[dict[str, Any]]]:
    """Busca a curva horaria compacta das proximas `horas` horas, ou None se a fonte falhar."""
    agora = datetime.now(timezone.utc)
    data = _buscar_previsao_bruta(region, forecast_days=4)
    if not data or "hourly" not in data:
        return None
    hourly = data["hourly"]
    indice = _indice_hora_corrente(hourly.get("time", []), agora)
    return compactar_curva_horaria(hourly, indice, horas)
