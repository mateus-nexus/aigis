"""
Modulo de configuracao central do A.I.GIS.

Centraliza:
    - Endpoints das fontes de dados publicas utilizadas.
    - Limiares de classificacao de risco (BAIXO / MODERADO / ALTO / CRITICO).
    - Pesos usados pelo agregador para combinar as seis ameacas.
    - Leitura de variaveis de ambiente para credenciais opcionais.
    - Carregamento da lista de regioes monitoradas a partir de regions.yaml.

Nenhuma credencial fica gravada em codigo-fonte. Tudo o que for sensivel
(chaves de API opcionais, credenciais de SMTP, URL de webhook) e lido de
variaveis de ambiente em tempo de execucao.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_REGIONS_FILE = BASE_DIR / "regions.yaml"
DEFAULT_DB_PATH = BASE_DIR / "aigis_data.sqlite3"


@dataclass(frozen=True)
class Region:
    """Representa uma regiao geografica monitorada pelo sistema."""

    id: str
    nome: str
    latitude: float
    longitude: float
    pais: str = ""
    populacao_estimada: int = 0

    def __post_init__(self) -> None:
        # Validacao geografica: impede que uma coordenada digitada errado
        # manualmente em regions.yaml (ou enviada via API) derrube o calculo
        # de risco silenciosamente ou posicione a regiao no lugar errado do
        # mapa. Isso substitui a confianca cega em digitacao manual por uma
        # verificacao explicita das faixas validas de latitude/longitude.
        if not (-90.0 <= self.latitude <= 90.0):
            raise ValueError(
                f"Latitude invalida para a regiao '{self.id}': {self.latitude} "
                "(deve estar entre -90 e 90)."
            )
        if not (-180.0 <= self.longitude <= 180.0):
            raise ValueError(
                f"Longitude invalida para a regiao '{self.id}': {self.longitude} "
                "(deve estar entre -180 e 180)."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "nome": self.nome,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "pais": self.pais,
            "populacao_estimada": self.populacao_estimada,
        }


def load_regions(path: Path = DEFAULT_REGIONS_FILE) -> list[Region]:
    """Carrega a lista de regioes monitoradas a partir de um arquivo YAML."""
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or []
    regioes: list[Region] = []
    for item in raw:
        regioes.append(
            Region(
                id=str(item["id"]),
                nome=str(item["nome"]),
                latitude=float(item["latitude"]),
                longitude=float(item["longitude"]),
                pais=str(item.get("pais", "")),
                populacao_estimada=int(item.get("populacao_estimada", 0)),
            )
        )
    return regioes


def slugify_id(nome: str, pais: str = "") -> str:
    """
    Gera um identificador de regiao a partir do nome (e opcionalmente do
    pais), para uso quando uma regiao e criada via geocodificacao e nao tem
    um id explicito. Remove acentos, espacos e caracteres especiais.
    """
    import unicodedata

    texto = f"{nome}_{pais}" if pais else nome
    texto_normalizado = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    texto_normalizado = texto_normalizado.lower().strip()
    slug = "".join(caractere if caractere.isalnum() else "_" for caractere in texto_normalizado)
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug.strip("_")


DUPLICATE_PROXIMITY_KM = 5.0


def append_region(region: Region, path: Path = DEFAULT_REGIONS_FILE) -> None:
    """
    Adiciona uma nova regiao ao arquivo de configuracao YAML, sem apagar as
    existentes. Alem do id ja usado, rejeita uma regiao cujas coordenadas
    fiquem a menos de DUPLICATE_PROXIMITY_KM de uma regiao ja cadastrada —
    isso evita registrar a mesma cidade duas vezes com nomes diferentes
    (por exemplo, uma vez digitada manualmente e outra via geocodificacao),
    o que desperdiçaria chamadas as fontes de dados publicas sem agregar
    cobertura real ao monitoramento.
    """
    from aigis.geo_utils import distancia_haversine_km

    existing_raw: list[dict[str, Any]] = []
    if path.exists():
        with open(path, "r", encoding="utf-8") as handle:
            existing_raw = yaml.safe_load(handle) or []

    if any(str(item.get("id")) == region.id for item in existing_raw):
        raise ValueError(f"Regiao com id '{region.id}' ja existe.")

    for item in existing_raw:
        try:
            distancia = distancia_haversine_km(
                region.latitude, region.longitude, float(item["latitude"]), float(item["longitude"])
            )
        except (KeyError, TypeError, ValueError):
            continue
        if distancia <= DUPLICATE_PROXIMITY_KM:
            raise ValueError(
                f"Regiao muito proxima de '{item.get('nome', item.get('id'))}' "
                f"({distancia:.1f}km de distancia, limite {DUPLICATE_PROXIMITY_KM}km). "
                "Provavelmente a mesma localidade ja monitorada."
            )

    existing_raw.append(region.to_dict())
    with open(path, "w", encoding="utf-8") as handle:
        yaml.safe_dump(existing_raw, handle, allow_unicode=True, sort_keys=False)


# ---------------------------------------------------------------------------
# Endpoints das fontes de dados publicas (nenhuma exige chave para uso basico)
# ---------------------------------------------------------------------------

class DataSourceEndpoints:
    OPEN_METEO_FORECAST = "https://api.open-meteo.com/v1/forecast"
    OPEN_METEO_FLOOD = "https://flood-api.open-meteo.com/v1/flood"
    OPEN_METEO_GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
    OPEN_METEO_ELEVATION = "https://api.open-meteo.com/v1/elevation"
    USGS_EARTHQUAKES_DAY = (
        "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson"
    )
    USGS_EARTHQUAKES_WEEK_SIGNIFICANT = (
        "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_week.geojson"
    )

    # Chave opcional para planos de maior volume da Open-Meteo. Se ausente,
    # o sistema opera normalmente no nivel de uso gratuito.
    OPEN_METEO_API_KEY = os.environ.get("AIGIS_OPENMETEO_API_KEY", "")


@dataclass(frozen=True)
class MapConfig:
    """
    Configuracao do provedor de mapa do painel web. A chave da CARTO (usada
    no estilo Voyager) e opcional: sem ela, o painel usa automaticamente o
    nivel gratuito e sem chave da CARTO/OpenStreetMap (ver static/index.html).
    Com uma chave configurada, o painel passa a usar o estilo Voyager com
    maior limite de requisicoes e maxZoom 20.

    A chave nunca fica gravada em codigo-fonte: e lida da variavel de
    ambiente AIGIS_CARTO_API_KEY em tempo de execucao e servida ao painel
    web via o endpoint GET /config (aigis/api.py), que e a forma correta de
    entregar uma chave de mapa (feita para uso no navegador) sem versiona-la
    junto com o restante do codigo.
    """

    carto_api_key: str = field(default_factory=lambda: os.environ.get("AIGIS_CARTO_API_KEY", ""))

    @property
    def carto_habilitado(self) -> bool:
        return bool(self.carto_api_key) and self.carto_api_key != "YOUR_KEY"


# ---------------------------------------------------------------------------
# Limiares de classificacao de risco
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RiskThresholds:
    """
    Define as faixas de escore (0 a 100) que classificam cada nivel de
    severidade. Os mesmos limiares sao usados para todas as ameacas, para
    manter a leitura do sistema consistente entre tipos de evento distintos.
    """

    baixo_max: float = 24.9
    moderado_max: float = 49.9
    alto_max: float = 74.9
    # acima de alto_max => CRITICO

    def classificar(self, escore: float) -> str:
        if escore <= self.baixo_max:
            return "BAIXO"
        if escore <= self.moderado_max:
            return "MODERADO"
        if escore <= self.alto_max:
            return "ALTO"
        return "CRITICO"


# Escore minimo, por ameaca individual, a partir do qual um alerta e disparado.
ALERT_DISPATCH_THRESHOLD = 50.0

# Escore minimo do indice composto da regiao para o alerta ser considerado CRITICO
# no despacho multi-canal (usado para decidir, por exemplo, se o canal de e-mail
# deve ser acionado alem do console).
CRITICAL_DISPATCH_THRESHOLD = 75.0


# ---------------------------------------------------------------------------
# Pesos do agregador (usados em aigis/aggregator.py)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AggregatorWeights:
    """
    Peso relativo de cada ameaca no escore composto da regiao.
    A soma dos pesos e normalizada internamente pelo agregador, portanto
    nao e obrigatorio que somem exatamente 1.0.
    """

    flood: float = 1.0
    storm: float = 1.0
    heat: float = 0.8
    drought: float = 0.7
    wildfire: float = 0.8
    seismic: float = 1.0


# ---------------------------------------------------------------------------
# Configuracao de canais de alerta (variaveis de ambiente)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AlertingConfig:
    webhook_url: str = field(default_factory=lambda: os.environ.get("AIGIS_WEBHOOK_URL", ""))
    smtp_host: str = field(default_factory=lambda: os.environ.get("AIGIS_SMTP_HOST", ""))
    smtp_port: int = field(
        default_factory=lambda: int(os.environ.get("AIGIS_SMTP_PORT", "587") or "587")
    )
    smtp_user: str = field(default_factory=lambda: os.environ.get("AIGIS_SMTP_USER", ""))
    smtp_password: str = field(
        default_factory=lambda: os.environ.get("AIGIS_SMTP_PASSWORD", "")
    )
    alert_email_to: str = field(
        default_factory=lambda: os.environ.get("AIGIS_ALERT_EMAIL_TO", "")
    )

    @property
    def webhook_enabled(self) -> bool:
        return bool(self.webhook_url)

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_user and self.alert_email_to)


# ---------------------------------------------------------------------------
# Janela de previsao do sistema
# ---------------------------------------------------------------------------

FORECAST_WINDOW_MIN_HOURS = 24
FORECAST_WINDOW_MAX_HOURS = 72

# Numero de dias de historico de precipitacao usados como referencia para
# calculo de deficit de chuva (seca) e umidade relativa historica (calor).
HISTORICAL_REFERENCE_DAYS = 30
