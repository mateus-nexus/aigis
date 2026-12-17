"""
aigis/route_resilience.py

Risco Preditivo de Isolamento de Rotas (Dynamic Route Cut-off Risk).

Modela a malha viaria ao redor de uma regiao como um grafo (OSMnx +
NetworkX quando disponivel; um grafo sintetico de fallback quando nao),
anota cada no com elevacao real (Open-Meteo Elevation API) para derivar
declividade e orientacao de vertente por aresta, classifica arestas como
"em risco" cruzando essa declividade com o risco de enchente/tempestade
JA CALCULADO pelo motor de risco do sistema, e calcula o "Time-to-
Isolation": o horizonte mais cedo (entre os ja computados pela linha do
tempo preditiva: 0, 12, 24, 48, 72h) em que um ponto de origem perde TODAS
as rotas viaveis para qualquer abrigo/zona segura.

### Dependencias opcionais

Este modulo tenta importar `osmnx`. Se nao estiver instalado, ou se a
chamada de rede para o OpenStreetMap (Overpass, via OSMnx) falhar (sem
internet, timeout, area sem dados mapeados), `construir_grafo_viario` cai
AUTOMATICAMENTE para um grafo sintetico local (uma grade regular de ruas
ao redor do ponto) — suficiente para exercitar toda a logica de
Time-to-Isolation e para desenvolvimento/teste sem rede, mas SEM nomes de
rua reais. O grafo sintetico marca `grafo.graph["sintetico"] = True`;
aigis/hyperlocal_alert.py verifica essa flag e NUNCA cita uma rua do grafo
sintetico como se fosse real.

`networkx` (puro Python, dependencia leve) e obrigatorio para este modulo
— sem ele, nenhuma funcao aqui funciona, nem o modo sintetico. `osmnx`
(que traz geopandas/shapely e, por baixo, GDAL/GEOS) e OPCIONAL: sem ele,
so o modo sintetico fica disponivel. Importar aigis.route_resilience e
sempre seguro mesmo sem nenhuma das duas instaladas — so as funcoes que
realmente precisam delas falham, com uma excecao clara
(RedeViariaIndisponivel), em vez de um ImportError na importacao do
modulo. Isso mantem o restante do sistema (API, risk_models, etc.)
funcionando normalmente mesmo que este modulo opcional nao possa ser
usado em um ambiente de deploy sem essas dependencias pesadas.

### Limitacao metodologica

A classificacao de "aresta em risco de colapso" por declividade e um
PROXY de engenharia, nao um laudo geotecnico ou hidrologico: usa um
limiar de declividade configuravel (LimiaresIsolamento) combinado com o
escore de risco de enchente/tempestade ja calculado pelo sistema. NAO
substitui uma carta de susceptibilidade a deslizamento emitida por orgao
competente (ex.: CPRM, Defesa Civil municipal, Instituto Geologico).
Calibrar os limiares com dados locais antes de qualquer uso operacional
real — os valores padrao aqui sao pontos de partida razoaveis, nao
constantes cientificas.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Optional

import requests

from aigis.config import DataSourceEndpoints, Region
from aigis.geo_utils import distancia_haversine_km

logger = logging.getLogger("aigis.route_resilience")

try:
    import networkx as nx

    NETWORKX_DISPONIVEL = True
except ImportError:  # pragma: no cover - ambiente sem networkx instalado
    nx = None  # type: ignore[assignment]
    NETWORKX_DISPONIVEL = False

try:
    import osmnx as ox

    OSMNX_DISPONIVEL = True
except ImportError:  # pragma: no cover - dependencia pesada e opcional
    ox = None  # type: ignore[assignment]
    OSMNX_DISPONIVEL = False


class RedeViariaIndisponivel(Exception):
    """Levantada quando networkx nao esta instalado — nada neste modulo pode funcionar sem ele."""


# ---------------------------------------------------------------------------
# Limiares de classificacao (proxy de engenharia — ver aviso no docstring
# do modulo). Centralizados aqui para facilitar recalibracao local.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LimiaresIsolamento:
    # --- deslizamento / queda de arvores (declividade) ---
    declive_perigoso_pct: float = 25.0  # ~14 graus; acima disso, trecho e candidato a colapso sob saturacao
    escore_enchente_critico: float = 50.0  # escore de enchente a partir do qual a declividade perigosa "ativa"
    escore_tempestade_critico: float = 60.0  # idem para tempestade/vento (queda de arvores/postes bloqueando via)
    raio_busca_km: float = 3.0  # raio da malha viaria baixada ao redor da regiao (modo OSMnx)

    # --- alagamento (ver anotar_suscetibilidade_alagamento) ---
    escore_enchente_alagamento: float = 50.0  # escore de enchente que "ativa" as vias suscetiveis a alagar
    raio_agua_m: float = 250.0  # so conta como "perto da agua" quem esta ate esta distancia
    hand_critico_m: float = 5.0  # altura acima do corpo hidrico mais proximo (HAND) a partir da qual NAO alaga
    raio_vale_m: float = 300.0  # vizinhanca usada para detectar fundo de vale
    vale_critico_m: float = 5.0  # no a pelo menos esta altura ABAIXO da media da vizinhanca = fundo de vale
    minimo_vizinhos_vale: int = 3  # com menos vizinhos o relevo local nao e estimavel (e nao se chuta)
    passo_amostragem_agua_m: float = 40.0  # espacamento dos pontos amostrados ao longo de rios/canais
    max_pontos_agua_elevacao: int = 300  # teto de pontos de agua cuja cota e consultada (limita chamadas de rede)
    max_nos_analise: int = 8000  # malha maior que isto nao e analisada: a elevacao sai em lotes de 100 (limite de uso da API)


# ---------------------------------------------------------------------------
# Elevacao real (Open-Meteo Elevation API — gratuita, sem chave)
# ---------------------------------------------------------------------------


def buscar_elevacoes(coordenadas: list[tuple[float, float]]) -> list[Optional[float]]:
    """
    Busca a elevacao (metros) de uma lista de coordenadas (lat, lon) via a
    API publica de elevacao da Open-Meteo, em lotes de ate 100 pontos por
    chamada. Retorna None para pontos que falharem, preservando ordem e
    tamanho da lista de entrada — nunca lanca excecao por falha de rede.
    """
    if not coordenadas:
        return []

    resultados: list[Optional[float]] = [None] * len(coordenadas)
    tamanho_lote = 100
    for inicio in range(0, len(coordenadas), tamanho_lote):
        lote = coordenadas[inicio : inicio + tamanho_lote]
        params = {
            "latitude": ",".join(str(lat) for lat, _ in lote),
            "longitude": ",".join(str(lon) for _, lon in lote),
        }
        try:
            resposta = requests.get(DataSourceEndpoints.OPEN_METEO_ELEVATION, params=params, timeout=15)
            resposta.raise_for_status()
            dados = resposta.json()
            elevacoes = dados.get("elevation", [])
            for offset, valor in enumerate(elevacoes):
                indice = inicio + offset
                if indice < len(resultados):
                    resultados[indice] = float(valor) if valor is not None else None
        except (requests.RequestException, ValueError, KeyError) as exc:
            logger.warning("Falha ao buscar elevacao para lote de %d ponto(s): %s", len(lote), exc)

    return resultados


# ---------------------------------------------------------------------------
# Construcao do grafo viario (OSMnx real, com fallback sintetico)
# ---------------------------------------------------------------------------


def construir_grafo_viario(
    region: Region,
    limiares: LimiaresIsolamento = LimiaresIsolamento(),
    permitir_fallback: bool = True,
) -> Any:
    """
    Constroi o grafo viario ao redor da regiao. Tenta OSMnx (malha real do
    OpenStreetMap, com nomes de rua reais); se OSMnx nao estiver instalado OU
    a chamada de rede falhar, cai para um grafo sintetico (grade regular),
    sinalizado por `grafo.graph["sintetico"]`.

    `permitir_fallback=False` desliga essa queda silenciosa: sem malha real,
    levanta RedeViariaIndisponivel com o MOTIVO. E o modo para testar com
    dados reais — com o fallback ligado, uma falha do OSMnx passa despercebida
    e quem testa acredita ter validado o OpenStreetMap quando validou a grade.
    """
    if not NETWORKX_DISPONIVEL:
        raise RedeViariaIndisponivel("networkx nao esta instalado. Instale com: pip install networkx")

    motivo: str
    if OSMNX_DISPONIVEL:
        try:
            grafo = ox.graph_from_point(
                (region.latitude, region.longitude),
                dist=limiares.raio_busca_km * 1000,
                network_type="drive",
                simplify=True,
            )
            grafo.graph["sintetico"] = False
            grafo.graph["fonte"] = "osmnx"
            logger.info(
                "Grafo viario real obtido via OSMnx para %s (%d nos, %d arestas)",
                region.id, grafo.number_of_nodes(), grafo.number_of_edges(),
            )
            return grafo
        except Exception as exc:  # noqa: BLE001 - qualquer falha de rede/parsing do OSMnx
            motivo = f"OSMnx falhou: {exc}"
            logger.warning("OSMnx indisponivel ou falhou para %s (%s).", region.id, exc)
    else:
        motivo = "osmnx nao esta instalado (pip install -r requirements-optional.txt)"

    if not permitir_fallback:
        raise RedeViariaIndisponivel(f"Malha viaria real exigida, mas indisponivel: {motivo}")
    logger.warning("Usando grafo sintetico de fallback para %s.", region.id)
    return _grafo_sintetico(region, limiares)


def _grafo_sintetico(
    region: Region,
    limiares: LimiaresIsolamento,
    tamanho_grade: int = 7,
    espacamento_km: float = 0.5,
) -> Any:
    """
    Grafo de fallback: uma grade regular `tamanho_grade` x `tamanho_grade`
    de nos centrada na regiao, espacados por `espacamento_km`, conectados
    aos 4 vizinhos ortogonais (padrao simplificado de quarteirao). Usado
    apenas quando OSMnx esta indisponivel — suficiente para exercitar a
    logica de Time-to-Isolation, mas SEM topologia real nem nomes de via
    verdadeiros (cada aresta recebe um nome generico "Via sintetica").
    """
    grafo = nx.MultiDiGraph()
    grafo.graph["sintetico"] = True
    grafo.graph["fonte"] = "grade_sintetica"

    metade = tamanho_grade // 2
    grau_por_km_lat = 1.0 / 111.0  # aproximacao padrao: 1 grau de latitude ~= 111km
    grau_por_km_lon = 1.0 / (111.0 * max(0.1, math.cos(math.radians(region.latitude))))

    def no_id(i: int, j: int) -> str:
        return f"sint_{i}_{j}"

    for i in range(-metade, metade + 1):
        for j in range(-metade, metade + 1):
            lat = region.latitude + i * espacamento_km * grau_por_km_lat
            lon = region.longitude + j * espacamento_km * grau_por_km_lon
            grafo.add_node(no_id(i, j), y=lat, x=lon)

    for i in range(-metade, metade + 1):
        for j in range(-metade, metade + 1):
            atual = no_id(i, j)
            for di, dj in ((1, 0), (0, 1)):
                vizinho_i, vizinho_j = i + di, j + dj
                if -metade <= vizinho_i <= metade and -metade <= vizinho_j <= metade:
                    vizinho = no_id(vizinho_i, vizinho_j)
                    comprimento_m = espacamento_km * 1000
                    grafo.add_edge(atual, vizinho, length=comprimento_m, name=f"Via sintetica {atual}-{vizinho}")
                    grafo.add_edge(vizinho, atual, length=comprimento_m, name=f"Via sintetica {vizinho}-{atual}")

    logger.info("Grafo sintetico de fallback gerado para %s (%d nos)", region.id, grafo.number_of_nodes())
    return grafo


# ---------------------------------------------------------------------------
# Elevacao, declividade e orientacao de vertente por aresta
# ---------------------------------------------------------------------------


def anotar_elevacao_e_declividade(grafo: Any) -> Any:
    """
    Anota cada no do grafo com elevacao real (Open-Meteo Elevation API) e
    cada aresta com declividade (%) e orientacao de vertente (graus,
    0=norte, sentido horario) derivadas da diferenca de elevacao entre os
    nos conectados e da distancia geografica real entre eles.
    """
    nos = list(grafo.nodes(data=True))
    coordenadas = [(dados.get("y"), dados.get("x")) for _, dados in nos]
    elevacoes = buscar_elevacoes(coordenadas)

    for (no_id, _dados), elevacao in zip(nos, elevacoes):
        grafo.nodes[no_id]["elevacao_m"] = elevacao

    for origem, destino, _chave, dados_aresta in grafo.edges(keys=True, data=True):
        elevacao_origem = grafo.nodes[origem].get("elevacao_m")
        elevacao_destino = grafo.nodes[destino].get("elevacao_m")
        comprimento_m = dados_aresta.get("length") or 0

        if elevacao_origem is None or elevacao_destino is None or comprimento_m <= 0:
            dados_aresta["declividade_pct"] = None
            dados_aresta["orientacao_graus"] = None
            dados_aresta["aspecto_graus"] = None
            continue

        delta_elevacao = elevacao_destino - elevacao_origem
        dados_aresta["declividade_pct"] = round(abs(delta_elevacao) / comprimento_m * 100, 1)

        lat1, lon1 = grafo.nodes[origem]["y"], grafo.nodes[origem]["x"]
        lat2, lon2 = grafo.nodes[destino]["y"], grafo.nodes[destino]["x"]
        rumo = _orientacao_bearing(lat1, lon1, lat2, lon2)
        dados_aresta["orientacao_graus"] = round(rumo, 1)

        # Aspecto da vertente: direcao para onde o terreno DESCE (e e isso
        # que "encosta voltada para o Sul" significa). O rumo origem->destino
        # so coincide com a direcao de descida quando o destino e mais baixo
        # que a origem; caso contrario, a descida aponta no sentido oposto.
        aspecto = rumo if delta_elevacao < 0 else (rumo + 180.0) % 360.0
        dados_aresta["aspecto_graus"] = round(aspecto, 1)

    return grafo


def _orientacao_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Orientacao (bearing) de (lat1,lon1) para (lat2,lon2), em graus, 0=norte, sentido horario."""
    lat1_r, lat2_r = math.radians(lat1), math.radians(lat2)
    delta_lon = math.radians(lon2 - lon1)
    x = math.sin(delta_lon) * math.cos(lat2_r)
    y = math.cos(lat1_r) * math.sin(lat2_r) - math.sin(lat1_r) * math.cos(lat2_r) * math.cos(delta_lon)
    bearing = math.degrees(math.atan2(x, y))
    return (bearing + 360) % 360


def orientacao_cardinal(graus: float) -> str:
    """Converte um angulo de orientacao (graus) no ponto cardinal/colateral mais proximo."""
    direcoes = ["Norte", "Nordeste", "Leste", "Sudeste", "Sul", "Sudoeste", "Oeste", "Noroeste"]
    indice = round(graus / 45) % 8
    return direcoes[indice]


# ---------------------------------------------------------------------------
# Alagamento: cota baixa, fundo de vale e proximidade de corpos hidricos
# ---------------------------------------------------------------------------
#
# A regra por declividade (abaixo) so enxerga ESCORREGAMENTO. Mas rua que
# alaga e, em geral, rua PLANA, em fundo de vale, junto a um rio ou canal —
# exatamente o tipo de via que a declividade nunca marca. Sem esta analise,
# o sistema podia concluir "a rota nao e cortada" para uma rua que vai
# alagar: uma falsa seguranca. Dois indicadores independentes:
#
#   1. HAND (altura acima da drenagem mais proxima): cota do no menos a cota
#      do corpo hidrico mais proximo. Proximidade sozinha nao basta — uma rua
#      a 100 m do rio mas 30 m acima dele nao alaga; uma a 100 m e 2 m acima,
#      sim. Exige corpos hidricos do OpenStreetMap (OSMnx) e a cota deles.
#   2. Fundo de vale: no varios metros abaixo da media da vizinhanca. Usa so
#      as cotas da propria malha, entao funciona mesmo sem dados de corpos
#      hidricos (cobre o caso do corrego nao mapeado).
#
# LIMITACAO: a cota vem de um modelo digital de elevacao de ~90 m (erro
# vertical da ordem de 4 m), do mesmo tamanho dos limiares de 5 m. Isto e uma
# TRIAGEM de vias candidatas a alagar, nao uma cota de inundacao medida; ele
# erra nos dois sentidos. Nao substitui mapa de risco de inundacao nem a
# observacao local. Por isso o resultado carrega `confianca`, e a ausencia de
# vias marcadas NUNCA e apresentada como garantia de que a rota esta livre.


def _distancia_plana_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia em metros por projecao plana local; erro desprezivel nas escalas usadas aqui (< 1 km)."""
    m_por_grau_lat = 110_540.0
    m_por_grau_lon = 111_320.0 * math.cos(math.radians((lat1 + lat2) / 2.0))
    return math.hypot((lat2 - lat1) * m_por_grau_lat, (lon2 - lon1) * m_por_grau_lon)


class _GradeEspacial:
    """Indice em grade: busca pontos proximos sem comparar todos contra todos (O(n) em vez de O(n^2))."""

    def __init__(self, itens: list[tuple[float, float, Any]], celula_graus: float) -> None:
        self.celula = celula_graus
        self.celulas: dict[tuple[int, int], list[tuple[float, float, Any]]] = {}
        for lat, lon, carga in itens:
            self.celulas.setdefault(self._chave(lat, lon), []).append((lat, lon, carga))

    def _chave(self, lat: float, lon: float) -> tuple[int, int]:
        return (math.floor(lat / self.celula), math.floor(lon / self.celula))

    def proximos(self, lat: float, lon: float, raio_m: float) -> list[tuple[float, float, float, Any]]:
        n_lat = max(1, math.ceil(raio_m / (self.celula * 110_540.0)))
        n_lon = max(1, math.ceil(raio_m / (self.celula * 111_320.0 * max(0.1, math.cos(math.radians(lat))))))
        c_lat, c_lon = self._chave(lat, lon)
        achados: list[tuple[float, float, float, Any]] = []
        for i in range(c_lat - n_lat, c_lat + n_lat + 1):
            for j in range(c_lon - n_lon, c_lon + n_lon + 1):
                for plat, plon, carga in self.celulas.get((i, j), ()):
                    d = _distancia_plana_m(lat, lon, plat, plon)
                    if d <= raio_m:
                        achados.append((d, plat, plon, carga))
        return achados


def amostrar_polilinha(coords: list[tuple[float, float]], passo_m: float) -> list[tuple[float, float]]:
    """
    Adensa uma polilinha (lat, lon) com um ponto a cada `passo_m` metros. Sem
    isso, a distancia "ao ponto mais proximo" de um rio ou lago seria medida
    ate o vertice mais proximo, e um trecho reto longo sem vertices pareceria
    mais distante do que realmente esta.
    """
    if not coords:
        return []
    pontos = [coords[0]]
    for (la1, lo1), (la2, lo2) in zip(coords, coords[1:]):
        comprimento = _distancia_plana_m(la1, lo1, la2, lo2)
        n = max(1, math.ceil(comprimento / passo_m)) if passo_m > 0 else 1
        for k in range(1, n + 1):
            f = k / n
            pontos.append((la1 + (la2 - la1) * f, lo1 + (lo2 - lo1) * f))
    return pontos


def coordenadas_da_geometria(geom: Any) -> list[list[tuple[float, float]]]:
    """
    Extrai linhas (lat, lon) de uma geometria do tipo shapely SEM importar
    shapely (duck-typing): serve a LineString, Polygon (so o contorno externo),
    Point e colecoes. Coordenadas shapely vem como (x=lon, y=lat); aqui
    invertidas para (lat, lon).
    """
    tipo = getattr(geom, "geom_type", "")
    if tipo == "Point":
        return [[(geom.y, geom.x)]]
    if tipo in ("LineString", "LinearRing"):
        return [[(c[1], c[0]) for c in geom.coords]]
    if tipo == "Polygon":
        return [[(c[1], c[0]) for c in geom.exterior.coords]]
    filhas = getattr(geom, "geoms", None)
    if filhas is not None:
        linhas: list[list[tuple[float, float]]] = []
        for g in filhas:
            linhas.extend(coordenadas_da_geometria(g))
        return linhas
    return []


def _afinar(pontos: list[tuple[float, float]], maximo: int) -> list[tuple[float, float]]:
    """Reduz a lista a no maximo `maximo` pontos, escolhendo-os espacados por igual (limita chamadas de elevacao)."""
    if maximo <= 0 or len(pontos) <= maximo:
        return pontos
    passo = math.ceil(len(pontos) / maximo)
    return pontos[::passo]


def buscar_pontos_agua(
    region: Region, limiares: LimiaresIsolamento = LimiaresIsolamento()
) -> Optional[list[dict[str, Any]]]:
    """
    Pontos amostrados ao longo dos corpos hidricos do OpenStreetMap ao redor
    da regiao, cada um com sua cota: [{"lat", "lon", "elevacao_m"}, ...].

    O retorno distingue dois casos que NAO podem ser confundidos:
      - None  -> nao foi possivel consultar (sem osmnx, sem rede, erro). "Nao sei."
      - []    -> a consulta funcionou e nao ha agua mapeada no raio.
    Tratar "nao sei" como "nao ha agua" e exatamente a falsa seguranca que este
    modulo existe para evitar.
    """
    if not OSMNX_DISPONIVEL:
        return None
    try:  # pragma: no cover - exige rede e osmnx
        raio_m = limiares.raio_busca_km * 1000.0 + limiares.raio_agua_m
        feicoes = ox.features_from_point(
            (region.latitude, region.longitude),
            tags={"natural": "water", "waterway": ["river", "stream", "canal", "drain"]},
            dist=raio_m,
        )
        if feicoes is None or feicoes.empty:
            return []
        pontos: list[tuple[float, float]] = []
        for geom in feicoes.geometry:
            if geom is None or geom.is_empty:
                continue
            for linha in coordenadas_da_geometria(geom):
                pontos.extend(amostrar_polilinha(linha, limiares.passo_amostragem_agua_m))
        pontos = _afinar(pontos, limiares.max_pontos_agua_elevacao)
        elevacoes = buscar_elevacoes(pontos)
        return [{"lat": la, "lon": lo, "elevacao_m": el} for (la, lo), el in zip(pontos, elevacoes)]
    except Exception as exc:  # noqa: BLE001 - qualquer falha vira "nao sei", nunca "nao ha agua"
        # Versoes do OSMnx levantam InsufficientResponseError quando NAO ha feicoes:
        # isso e uma consulta bem-sucedida sem agua, nao uma falha.
        if exc.__class__.__name__ == "InsufficientResponseError":
            return []
        logger.warning("Consulta de corpos hidricos falhou para %s (%s); alagamento sera avaliado sem eles.", region.id, exc)
        return None


def distancia_minima_agua_m(latitude: float, longitude: float, pontos_agua: Optional[list[dict[str, Any]]]) -> Optional[float]:
    """Distancia (m) ao ponto de agua mais proximo, ou None se nao ha dado ("nao sei") ou nao ha agua mapeada."""
    if not pontos_agua:
        return None
    return round(min(_distancia_plana_m(latitude, longitude, p["lat"], p["lon"]) for p in pontos_agua), 0)


def anotar_suscetibilidade_alagamento(
    grafo: Any,
    pontos_agua: Optional[list[dict[str, Any]]],
    limiares: LimiaresIsolamento = LimiaresIsolamento(),
) -> Any:
    """
    Marca cada no como `suscetivel_alagamento` (e cada aresta, se algum de seus
    extremos for suscetivel) por dois criterios independentes — ver o bloco de
    comentarios desta secao. Requer que os nos ja tenham `elevacao_m`.

    `pontos_agua`: saida de `buscar_pontos_agua` (None = nao consultado).
    Grava em `grafo.graph["alagamento"]` o que de fato foi avaliado, para que
    quem consome o resultado saiba se pode afirmar "sem corte por alagamento"
    ou so "alagamento nao avaliado".
    """
    nos = [(no, d) for no, d in grafo.nodes(data=True) if d.get("y") is not None and d.get("x") is not None]
    com_cota = [(d["y"], d["x"], no) for no, d in nos if d.get("elevacao_m") is not None]
    grade_nos = _GradeEspacial(com_cota, 0.003)

    agua_com_cota = [p for p in (pontos_agua or []) if p.get("elevacao_m") is not None]
    # Agua "avaliada": ou sabemos onde ela esta E a cota (HAND calculavel), ou sabemos
    # que nao ha agua no raio. Agua consultada mas sem cota nao permite calcular HAND.
    agua_avaliada = pontos_agua is not None and (len(pontos_agua) == 0 or bool(agua_com_cota))
    grade_agua = _GradeEspacial([(p["lat"], p["lon"], p["elevacao_m"]) for p in agua_com_cota], 0.0015)

    vale_estimados = 0
    suscetiveis = 0
    for no, dados in nos:
        dados["dist_agua_m"] = None
        dados["hand_m"] = None
        dados["posicao_relativa_m"] = None
        dados["suscetivel_alagamento"] = False
        dados["motivos_alagamento"] = []
        elevacao = dados.get("elevacao_m")
        if elevacao is None:
            continue
        lat, lon = dados["y"], dados["x"]
        motivos: list[str] = []

        if agua_com_cota:
            candidatos = grade_agua.proximos(lat, lon, limiares.raio_agua_m)
            if candidatos:
                distancia, _la, _lo, cota_agua = min(candidatos, key=lambda t: t[0])
                hand = elevacao - cota_agua
                dados["dist_agua_m"] = round(distancia, 0)
                dados["hand_m"] = round(hand, 1)
                if hand <= limiares.hand_critico_m:
                    motivos.append("proximidade_agua_cota_baixa")

        vizinhas = [
            grafo.nodes[no_v]["elevacao_m"]
            for (_d, _la, _lo, no_v) in grade_nos.proximos(lat, lon, limiares.raio_vale_m)
            if no_v != no
        ]
        if len(vizinhas) >= limiares.minimo_vizinhos_vale:
            vale_estimados += 1
            posicao = elevacao - sum(vizinhas) / len(vizinhas)
            dados["posicao_relativa_m"] = round(posicao, 1)
            if posicao <= -limiares.vale_critico_m:
                motivos.append("fundo_de_vale")

        if motivos:
            dados["suscetivel_alagamento"] = True
            dados["motivos_alagamento"] = motivos
            suscetiveis += 1

    for u, v, _k, dados_aresta in grafo.edges(keys=True, data=True):
        dados_aresta["suscetivel_alagamento"] = bool(
            grafo.nodes[u].get("suscetivel_alagamento") or grafo.nodes[v].get("suscetivel_alagamento")
        )

    vale_avaliado = bool(com_cota) and (vale_estimados / len(com_cota)) >= 0.5
    grafo.graph["alagamento"] = {
        "executada": bool(agua_avaliada or vale_avaliado),
        "completa": bool(agua_avaliada and vale_avaliado),
        "agua_consultada": pontos_agua is not None,
        "agua_avaliada": bool(agua_avaliada),
        "pontos_agua": len(pontos_agua) if pontos_agua is not None else None,
        "vale_avaliado": vale_avaliado,
        "nos_suscetiveis": suscetiveis,
        "confianca": (
            "baixa: relevo de modelo digital de ~90 m (erro vertical da ordem de 4 m, proximo dos limiares); "
            "triagem de vias candidatas a alagar, nao cota de inundacao medida"
        ),
    }
    return grafo


# ---------------------------------------------------------------------------
# Classificacao de arestas em risco (proxy: declividade x risco ja calculado)
# ---------------------------------------------------------------------------


def classificar_arestas_em_risco(
    grafo: Any,
    avaliacao_regiao: Any,
    limiares: LimiaresIsolamento = LimiaresIsolamento(),
) -> Any:
    """
    Marca cada aresta como `em_risco` e registra o(s) motivo(s) em
    `motivos_risco` (e o primeiro em `motivo_risco`), usando o risco JA
    CALCULADO pelo motor para a regiao no horizonte de `avaliacao_regiao`
    (um RegionRiskAssessment — "agora" ou qualquer horizonte da trajetoria).

    Tres motivos, cada um com sua propria condicao de ativacao:

      deslizamento  declividade >= limiar E escore de enchente critico
                    (chuva satura a encosta).
      tempestade    declividade >= limiar E escore de tempestade critico
                    (arvores e postes caindo sobre a via); so se nao houver
                    ja deslizamento.
      alagamento    via marcada por `anotar_suscetibilidade_alagamento` E
                    escore de enchente >= `escore_enchente_alagamento`. Vento
                    NAO alaga rua: tempestade critica sozinha nao ativa isto.

    Proxy de engenharia, nao laudo (ver avisos do modulo e da secao de alagamento).
    """
    escores = getattr(avaliacao_regiao, "escores", {}) or {}
    escore_enchente = escores.get("enchente")
    escore_tempestade = escores.get("tempestade")

    enchente_critica = bool(escore_enchente and escore_enchente.escore >= limiares.escore_enchente_critico)
    enchente_alaga = bool(escore_enchente and escore_enchente.escore >= limiares.escore_enchente_alagamento)
    tempestade_critica = bool(escore_tempestade and escore_tempestade.escore >= limiares.escore_tempestade_critico)

    for _origem, _destino, _chave, dados_aresta in grafo.edges(keys=True, data=True):
        motivos: list[str] = []
        declividade = dados_aresta.get("declividade_pct")
        if declividade is not None and declividade >= limiares.declive_perigoso_pct:
            if enchente_critica:
                motivos.append("deslizamento")
            elif tempestade_critica:
                motivos.append("tempestade")
        if dados_aresta.get("suscetivel_alagamento") and enchente_alaga:
            motivos.append("alagamento")
        dados_aresta["em_risco"] = bool(motivos)
        dados_aresta["motivos_risco"] = motivos
        dados_aresta["motivo_risco"] = motivos[0] if motivos else None

    return grafo


# ---------------------------------------------------------------------------
# No mais proximo de uma coordenada (funciona igual no grafo real e no sintetico)
# ---------------------------------------------------------------------------


def no_mais_proximo(grafo: Any, latitude: float, longitude: float) -> Optional[str]:
    """
    Encontra o no do grafo mais proximo de uma coordenada. Implementado de
    forma independente de `osmnx.distance.nearest_nodes` para funcionar
    identicamente no grafo real (OSMnx) e no grafo sintetico de fallback.
    """
    melhor_no: Optional[str] = None
    melhor_distancia: Optional[float] = None
    for no_id, dados in grafo.nodes(data=True):
        lat, lon = dados.get("y"), dados.get("x")
        if lat is None or lon is None:
            continue
        distancia = distancia_haversine_km(latitude, longitude, lat, lon)
        if melhor_distancia is None or distancia < melhor_distancia:
            melhor_distancia = distancia
            melhor_no = no_id
    return melhor_no


# ---------------------------------------------------------------------------
# Time-to-Isolation
# ---------------------------------------------------------------------------


@dataclass
class ResultadoIsolamento:
    region_id: str
    no_origem: str
    horizonte_isolamento_horas: Optional[int]  # None = nao isola dentro da janela analisada
    rota_segura_mais_proxima: Optional[list[dict[str, Any]]]  # caminho (nos + coordenadas) valido AGORA (h=0)
    nome_primeira_via_segura: Optional[str]  # nome da primeira via do caminho acima, se grafo real
    detalhes_por_horizonte: dict[int, bool]  # {horizonte: True se isolado naquele horizonte}
    usando_grafo_sintetico: bool
    # Campos abaixo tem valor padrao para nao quebrar quem constroi o resultado posicionalmente.
    motivos_isolamento: list[str] = field(default_factory=list)  # causa(s) suficiente(s) do primeiro corte
    analise_alagamento: dict[str, Any] = field(default_factory=dict)  # o que de fato foi avaliado sobre alagamento
    malha_desconexa: bool = False  # ponto sem caminho ate a zona segura mesmo SEM nenhum risco
    origem_em_zona_alagavel: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "region_id": self.region_id,
            "no_origem": self.no_origem,
            "horizonte_isolamento_horas": self.horizonte_isolamento_horas,
            "rota_segura_mais_proxima": self.rota_segura_mais_proxima,
            "nome_primeira_via_segura": self.nome_primeira_via_segura,
            "detalhes_por_horizonte": {str(h): v for h, v in self.detalhes_por_horizonte.items()},
            "usando_grafo_sintetico": self.usando_grafo_sintetico,
            "motivos_isolamento": self.motivos_isolamento,
            "analise_alagamento": self.analise_alagamento,
            "malha_desconexa": self.malha_desconexa,
            "origem_em_zona_alagavel": self.origem_em_zona_alagavel,
        }


_PRIORIDADE_MOTIVOS = ["alagamento", "deslizamento", "tempestade"]


def _alcanca_algum_seguro(
    grafo_h: Any,
    no_origem: str,
    nos_seguros: list[str],
    motivos_removidos: Optional[set[str]] = None,
) -> tuple[bool, Any, Optional[str]]:
    """
    Verifica se `no_origem` alcanca algum no seguro. `motivos_removidos=None`
    remove toda aresta em risco; um conjunto remove so as arestas sinalizadas
    por algum desses motivos (conjunto vazio = nao remove nada). Devolve
    (alcanca, subgrafo_usado, no_seguro_alcancado).
    """
    mantidas = []
    for u, v, k, d in grafo_h.edges(keys=True, data=True):
        if motivos_removidos is None:
            bloqueada = bool(d.get("em_risco"))
        else:
            bloqueada = any(m in motivos_removidos for m in d.get("motivos_risco", []))
        if not bloqueada:
            mantidas.append((u, v, k))
    subgrafo = grafo_h.edge_subgraph(mantidas).copy() if mantidas else nx.MultiDiGraph()
    for no_seguro in nos_seguros:
        if no_seguro in subgrafo and no_origem in subgrafo and nx.has_path(subgrafo, no_origem, no_seguro):
            return True, subgrafo, no_seguro
    return False, subgrafo, None


def calcular_tempo_para_isolamento(
    grafo: Any,
    no_origem: str,
    nos_seguros: list[str],
    trajetoria: dict[int, Any],
    limiares: LimiaresIsolamento = LimiaresIsolamento(),
) -> ResultadoIsolamento:
    """
    Para cada horizonte ja calculado pela linha do tempo preditiva (tipicamente
    0, 12, 24, 48, 72h — ver aigis.monitor.avaliar_trajetoria_regiao),
    classifica as arestas em risco usando o escore daquele horizonte e verifica
    se `no_origem` ainda alcanca algum no em `nos_seguros` no subgrafo que
    remove as arestas em risco. O "Time-to-Isolation" e o PRIMEIRO horizonte em
    que nenhuma rota sobrevive.

    Alem de QUANDO, informa POR QUE: `motivos_isolamento` lista as causas
    individualmente suficientes (se so o alagamento ja isola o ponto, a lista
    e ["alagamento"]); se nenhuma sozinha basta, lista todas as presentes.

    Protecao contra falso alarme: se o ponto nao alcanca a zona segura NEM
    SEM risco nenhum (malha recortada pelo raio da consulta, ruas de mao unica,
    zona segura fora da componente conexa), isso e um defeito da malha, nao um
    achado de risco. O resultado vem com `malha_desconexa=True` e SEM horizonte
    de isolamento: nao se manda ninguem evacuar por causa de um artefato.
    """
    if not NETWORKX_DISPONIVEL:
        raise RedeViariaIndisponivel("networkx nao esta instalado. Instale com: pip install networkx")
    if no_origem not in grafo:
        raise ValueError(f"No de origem '{no_origem}' nao existe no grafo.")
    if not nos_seguros:
        raise ValueError("E necessario informar ao menos um no seguro (abrigo/zona segura).")

    region_id = next((getattr(a, "region_id", "") for a in trajetoria.values()), "")
    sintetico = bool(grafo.graph.get("sintetico", False))
    analise_alagamento = dict(grafo.graph.get("alagamento", {"executada": False, "completa": False}))
    origem_alagavel = bool(grafo.nodes[no_origem].get("suscetivel_alagamento", False))

    base_alcanca, _sub, _ns = _alcanca_algum_seguro(grafo, no_origem, nos_seguros, motivos_removidos=set())
    if not base_alcanca:
        return ResultadoIsolamento(
            region_id=region_id, no_origem=no_origem, horizonte_isolamento_horas=None,
            rota_segura_mais_proxima=None, nome_primeira_via_segura=None,
            detalhes_por_horizonte={h: False for h in trajetoria},
            usando_grafo_sintetico=sintetico, motivos_isolamento=[],
            analise_alagamento=analise_alagamento, malha_desconexa=True,
            origem_em_zona_alagavel=origem_alagavel,
        )

    detalhes: dict[int, bool] = {}
    horizonte_isolamento: Optional[int] = None
    motivos_isolamento: list[str] = []
    rota_mais_proxima_agora: Optional[list[dict[str, Any]]] = None
    nome_primeira_via: Optional[str] = None

    for h in sorted(trajetoria.keys()):
        grafo_h = classificar_arestas_em_risco(grafo.copy(), trajetoria[h], limiares)
        alcanca, subgrafo_seguro, no_seguro = _alcanca_algum_seguro(grafo_h, no_origem, nos_seguros)

        if alcanca and h == 0 and rota_mais_proxima_agora is None:
            caminho = nx.shortest_path(subgrafo_seguro, no_origem, no_seguro, weight="length")
            rota_mais_proxima_agora = [
                {"no": no, "latitude": grafo_h.nodes[no].get("y"), "longitude": grafo_h.nodes[no].get("x")}
                for no in caminho
            ]
            if len(caminho) > 1:
                primeira_aresta = grafo_h.get_edge_data(caminho[0], caminho[1])
                if primeira_aresta:
                    nome_primeira_via = next(iter(primeira_aresta.values())).get("name")
                    if isinstance(nome_primeira_via, list):
                        nome_primeira_via = nome_primeira_via[0] if nome_primeira_via else None

        detalhes[h] = not alcanca
        if not alcanca and horizonte_isolamento is None:
            horizonte_isolamento = h
            presentes = [
                m for m in _PRIORIDADE_MOTIVOS
                if any(m in d.get("motivos_risco", []) for _u, _v, d in grafo_h.edges(data=True))
            ]
            suficientes = [
                m for m in presentes
                if not _alcanca_algum_seguro(grafo_h, no_origem, nos_seguros, {m})[0]
            ]
            motivos_isolamento = suficientes or presentes

    return ResultadoIsolamento(
        region_id=region_id,
        no_origem=no_origem,
        horizonte_isolamento_horas=horizonte_isolamento,
        rota_segura_mais_proxima=rota_mais_proxima_agora,
        nome_primeira_via_segura=nome_primeira_via,
        detalhes_por_horizonte=detalhes,
        usando_grafo_sintetico=sintetico,
        motivos_isolamento=motivos_isolamento,
        analise_alagamento=analise_alagamento,
        malha_desconexa=False,
        origem_em_zona_alagavel=origem_alagavel,
    )
