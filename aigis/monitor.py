"""
Orquestrador de ciclo do A.I.GIS.

Conecta as quatro camadas do sistema para uma regiao especifica:

    1. aigis.data_sources  -> busca os dados brutos das fontes publicas.
    2. aigis.risk_models    -> calcula o escore de cada uma das seis ameacas.
    3. aigis.aggregator     -> combina os escores em uma avaliacao unica.
    4. aigis.alerting       -> avalia limiares e despacha alertas.
    5. aigis.database       -> persiste a avaliacao e os alertas gerados.

Este modulo e o unico ponto do sistema que conhece todas as camadas ao
mesmo tempo; cada camada individual permanece independente e testavel
isoladamente.

Alem da avaliacao de "agora" (avaliar_regiao), este modulo tambem oferece
a linha do tempo preditiva (avaliar_trajetoria_regiao): a mesma logica de
calculo de risco aplicada a varios horizontes futuros (+12h, +24h, +48h,
+72h), reaproveitando a mesma funcao de composicao de escores
(_calcular_escores) para garantir que "agora" e "daqui a 48h" sejam
calculados exatamente da mesma forma, apenas com a janela de dados
deslocada no tempo.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from aigis.aggregator import RegionRiskAssessment, agregar_riscos
from aigis.alerting import Alert, AlertManager
from aigis.config import Region, load_regions
from aigis.data_sources import (
    SeismicEvent,
    WeatherSnapshot,
    fetch_flood_snapshot,
    fetch_recent_seismic_events,
    fetch_weather_horizons,
    fetch_weather_snapshot,
)
from aigis.database import Database
from aigis.realtime import gerenciador
from aigis.risk_models import (
    RiskScore,
    calcular_risco_enchente,
    calcular_risco_incendio,
    calcular_risco_onda_calor,
    calcular_risco_replica_sismica,
    calcular_risco_seca,
    calcular_risco_tempestade,
)

logger = logging.getLogger("aigis.monitor")

HORIZONTES_PADRAO: tuple[int, ...] = (0, 12, 24, 48, 72)


def _calcular_escores(
    clima: WeatherSnapshot,
    vazao_percentil_historico: Optional[float],
    sismos: list[SeismicEvent],
    referencia_temporal: datetime,
) -> list[RiskScore]:
    """
    Combina um WeatherSnapshot (de "agora" ou de um horizonte futuro) com o
    percentil de vazao do rio e a lista de sismos recentes em uma lista de
    RiskScore — a mesma logica usada tanto por avaliar_regiao quanto por
    avaliar_trajetoria_regiao, para que os dois caminhos calculem risco de
    forma identica.
    """
    escores = [
        calcular_risco_enchente(
            precipitacao_72h_mm=clima.precipitacao_acumulada_72h_mm,
            umidade_solo_0_1cm=clima.umidade_solo_0_1cm,
            umidade_solo_1_3cm=clima.umidade_solo_1_3cm,
            umidade_solo_3_9cm=clima.umidade_solo_3_9cm,
            vazao_percentil_historico=vazao_percentil_historico,
        ),
        calcular_risco_tempestade(
            rajada_vento_maxima_kmh=clima.rajada_vento_maxima_72h_kmh,
            queda_pressao_24h_hpa=clima.queda_pressao_24h_hpa,
            cape_maximo=clima.cape_maximo_72h,
        ),
        calcular_risco_onda_calor(
            temperatura_maxima_72h_c=clima.temperatura_maxima_72h_c,
            percentil_90_historico_c=clima.temperatura_percentil_90_historico_c,
            umidade_relativa_pct=clima.umidade_relativa_atual_pct,
        ),
        calcular_risco_seca(
            precipitacao_30d_mm=clima.precipitacao_acumulada_30d_mm,
            precipitacao_media_historica_30d_mm=clima.precipitacao_media_historica_30d_mm,
        ),
        calcular_risco_incendio(
            temperatura_atual_c=clima.temperatura_atual_c,
            umidade_relativa_pct=clima.umidade_relativa_atual_pct,
            vento_kmh=clima.rajada_vento_maxima_72h_kmh,
            precipitacao_30d_mm=clima.precipitacao_acumulada_30d_mm,
        ),
    ]

    if sismos:
        evento_principal = sismos[0]
        horas_desde_evento = (
            referencia_temporal - evento_principal.ocorrido_em
        ).total_seconds() / 3600.0
        escores.append(
            calcular_risco_replica_sismica(
                magnitude_evento_principal=evento_principal.magnitude,
                horas_desde_evento=horas_desde_evento,
                distancia_km=evento_principal.distancia_km_da_regiao,
            )
        )

    return escores


def avaliar_regiao(region: Region) -> RegionRiskAssessment:
    """Executa a coleta de dados e o calculo de risco completo para uma unica regiao, para "agora"."""
    clima = fetch_weather_snapshot(region)
    enchente_extra = fetch_flood_snapshot(region)
    sismos = fetch_recent_seismic_events(region)

    escores = _calcular_escores(
        clima, enchente_extra.vazao_percentil_historico, sismos, datetime.now(timezone.utc)
    )
    return agregar_riscos(region.id, region.nome, escores)


def avaliar_trajetoria_regiao(
    region: Region, horas: tuple[int, ...] = HORIZONTES_PADRAO
) -> Optional[dict[int, RegionRiskAssessment]]:
    """
    Calcula a linha do tempo preditiva de risco da regiao: uma
    RegionRiskAssessment para cada horizonte em `horas` (0 = agora),
    representando como o sistema avaliaria o risco desta regiao em cada um
    desses instantes futuros, com base no forecast meteorologico ja
    disponivel hoje (ver aigis.data_sources.fetch_weather_horizons).

    Duas simplificacoes deliberadas, registradas aqui por transparencia:

    - O percentil de vazao do rio (usado no risco de enchente) e calculado
      uma unica vez para "agora" e reaproveitado em todos os horizontes: a
      distribuicao historica de 90 dias usada no calculo nao muda de forma
      relevante dentro de uma janela de 72h, e a API de vazao tem
      resolucao diaria, nao horaria.
    - A probabilidade de replica sismica, ao contrario, E recalculada
      corretamente para cada horizonte: a Lei de Omori-Utsu depende do
      tempo decorrido desde o evento principal, entao o calculo usa
      `horas_desde_evento + h` a cada passo, capturando o decaimento real
      da probabilidade ao longo do tempo.

    Retorna None se a fonte de dados meteorologicos estiver indisponivel.
    """
    trajetorias_clima = fetch_weather_horizons(region, horas=horas)
    if trajetorias_clima is None:
        return None

    enchente_extra = fetch_flood_snapshot(region)
    sismos = fetch_recent_seismic_events(region)

    resultado: dict[int, RegionRiskAssessment] = {}
    for h, clima_h in trajetorias_clima.items():
        escores = _calcular_escores(
            clima_h, enchente_extra.vazao_percentil_historico, sismos, clima_h.obtido_em
        )
        resultado[h] = agregar_riscos(region.id, region.nome, escores)
    return resultado


def executar_ciclo(
    regions: list[Region] | None = None,
    database: Database | None = None,
    alert_manager: AlertManager | None = None,
) -> list[tuple[RegionRiskAssessment, list[Alert]]]:
    """
    Executa um ciclo completo de monitoramento sobre a lista de regioes
    informada (ou todas as regioes de regions.yaml, se nao informada).

    Retorna, para cada regiao, a avaliacao de risco e a lista de alertas
    gerados e despachados.
    """
    regioes = regions if regions is not None else load_regions()
    db = database or Database()
    alertas_manager = alert_manager or AlertManager()

    resultados: list[tuple[RegionRiskAssessment, list[Alert]]] = []

    for region in regioes:
        try:
            avaliacao = avaliar_regiao(region)
        except Exception as exc:  # noqa: BLE001 - protege o ciclo de falhas isoladas por regiao
            logger.error("Falha ao avaliar a regiao %s: %s", region.id, exc)
            continue

        db.salvar_avaliacao(avaliacao)
        gerenciador.emitir({"tipo": "risco_atualizado", "dados": avaliacao.to_dict()})

        alertas_gerados = alertas_manager.avaliar(avaliacao)
        for alerta in alertas_gerados:
            canais_com_sucesso = alertas_manager.despachar(alerta)
            db.registrar_alerta(
                region_id=alerta.region_id,
                region_nome=alerta.region_nome,
                tipo_ameaca=alerta.tipo_ameaca,
                escore=alerta.escore,
                nivel=alerta.nivel,
                mensagem=alerta.mensagem,
                criado_em=alerta.criado_em,
                canais_despachados=canais_com_sucesso,
            )
            gerenciador.emitir({"tipo": "alerta", "dados": alerta.to_dict()})

        resultados.append((avaliacao, alertas_gerados))

    return resultados
