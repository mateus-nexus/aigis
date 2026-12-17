"""
API REST e de tempo real do A.I.GIS, construida com FastAPI.

Expoe o estado do sistema (regioes monitoradas, avaliacoes de risco ao
vivo, alertas ativos e historico) para consumo por paineis, integracoes
externas ou sistemas de defesa civil, conforme descrito no README, secoes
5.3 e 13.

Alem dos endpoints REST tradicionais, esta API expoe um canal de tempo
real em `/ws`: sempre que uma avaliacao de risco e recalculada (pelo
Scheduler em segundo plano ou sob demanda via `/monitor/run-once` e
`/risk/{region_id}`), o resultado e transmitido imediatamente a todos os
paineis conectados, sem que precisem ficar consultando a API em intervalos
fixos.

IMPORTANTE sobre ordem de declaracao de rotas: o FastAPI/Starlette casa
rotas na ORDEM em que sao declaradas, nao pela mais especifica primeiro.
Uma rota parametrizada como `/risk/{region_id}` casa com QUALQUER caminho
de um segmento so, incluindo `/risk/current` ou `/risk/trajectory` — se
ela for declarada antes dessas rotas literais, elas ficam inalcancaveis
("shadowed"), e toda chamada a `/risk/current` ou `/risk/trajectory`
retorna 404 como se `region_id` fosse "current" ou "trajectory". Por isso
toda rota literal sob `/risk/...` esta declarada ANTES de `/risk/{region_id}`
neste arquivo — nao mova `/risk/{region_id}` para cima sem revisar isso.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from aigis.config import MapConfig, Region, append_region, load_regions, slugify_id
from aigis.data_sources import fetch_curva_offline, geocodificar_local
from aigis.database import Database
from aigis.monitor import avaliar_regiao, avaliar_trajetoria_regiao, executar_ciclo
from aigis.offline_engine import montar_bundle_offline
from aigis.realtime import gerenciador
from aigis.resilience_service import analisar_ponto

logger = logging.getLogger("aigis.api")

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(
    title="A.I.GIS",
    description=(
        "Sistema de antecipacao de catastrofes climaticas e geofisicas, "
        "com janela de alerta de 24 a 72 horas e atualizacao em tempo real."
    ),
    version="1.1.1",
)

_database = Database()
_inicio_processo = datetime.now(timezone.utc)


class NovaRegiao(BaseModel):
    """
    Cadastro de uma nova regiao. `id` e `nome` sao obrigatorios; latitude e
    longitude sao opcionais — quando omitidas, o sistema resolve as
    coordenadas automaticamente via geocodificacao a partir do `nome`
    (e do `pais`, se informado), eliminando a possibilidade de erro humano
    na digitacao manual de coordenadas.
    """

    id: Optional[str] = Field(None, description="Identificador unico (slug). Gerado a partir do nome se omitido.")
    nome: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    pais: str = ""
    populacao_estimada: int = 0


@app.on_event("startup")
async def _ao_iniciar() -> None:
    """Registra o event loop principal no gerenciador de tempo real."""
    gerenciador.registrar_loop(asyncio.get_running_loop())


@app.get("/config")
def configuracao_publica() -> dict:
    """
    Configuracao publica de front-end (nao sensivel): informa ao painel web
    qual provedor de mapa usar. Uma chave de mapa de provedor de tiles (como
    a da CARTO) e feita para ser usada no navegador — nao e um segredo do
    tipo chave de API de backend — mas ainda assim nao fica hardcoded no
    HTML versionado; e injetada aqui a partir da variavel de ambiente
    AIGIS_CARTO_API_KEY.
    """
    mapa = MapConfig()
    return {
        "carto_api_key": mapa.carto_api_key if mapa.carto_habilitado else "",
        "carto_habilitado": mapa.carto_habilitado,
    }


@app.get("/health")
def health() -> dict:
    ultimas = _database.ultimas_avaliacoes()
    ultimo_ciclo = max((item["avaliado_em"] for item in ultimas), default=None)
    return {
        "status": "operacional",
        "ativo_desde": _inicio_processo.isoformat(),
        "regioes_com_avaliacao_salva": len(ultimas),
        "ultimo_ciclo_registrado": ultimo_ciclo,
        "clientes_tempo_real_conectados": gerenciador.total_conectados(),
    }


@app.get("/regions")
def listar_regioes() -> list[dict]:
    return [regiao.to_dict() for regiao in load_regions()]


@app.get("/geocode")
def geocodificar(consulta: str, max_resultados: int = 5) -> list[dict]:
    """
    Busca coordenadas geograficas precisas a partir de um nome de local,
    usando a API publica de geocodificacao da Open-Meteo. Use este endpoint
    antes de POST /regions para confirmar a coordenada correta e evitar
    erros geograficos de digitacao manual.
    """
    resultados = geocodificar_local(consulta, max_resultados=max_resultados)
    return [
        {
            "nome": item.nome,
            "latitude": item.latitude,
            "longitude": item.longitude,
            "pais": item.pais,
            "regiao_admin": item.regiao_admin,
            "populacao_estimada": item.populacao_estimada,
            "fuso_horario": item.fuso_horario,
        }
        for item in resultados
    ]


@app.post("/regions", status_code=201)
def adicionar_regiao(nova_regiao: NovaRegiao) -> dict:
    latitude = nova_regiao.latitude
    longitude = nova_regiao.longitude
    pais = nova_regiao.pais
    populacao = nova_regiao.populacao_estimada

    if latitude is None or longitude is None:
        # Coordenadas nao informadas: resolve automaticamente pelo nome,
        # em vez de aceitar uma digitacao manual sujeita a erro.
        candidatos = geocodificar_local(nova_regiao.nome, max_resultados=1)
        if not candidatos:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Nao foi possivel geocodificar '{nova_regiao.nome}'. "
                    "Informe latitude e longitude manualmente ou verifique o nome."
                ),
            )
        melhor = candidatos[0]
        latitude = melhor.latitude
        longitude = melhor.longitude
        pais = pais or melhor.pais
        populacao = populacao or melhor.populacao_estimada

    region_id = nova_regiao.id or slugify_id(nova_regiao.nome, pais)

    try:
        regiao = Region(
            id=region_id,
            nome=nova_regiao.nome,
            latitude=latitude,
            longitude=longitude,
            pais=pais,
            populacao_estimada=populacao,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        append_region(regiao)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return regiao.to_dict()


def _trajetoria_para_dict(trajetoria: dict[int, object]) -> dict[str, dict]:
    return {str(h): avaliacao.to_dict() for h, avaliacao in trajetoria.items()}


# ---------------------------------------------------------------------
# Rotas literais sob /risk/... — DEVEM vir antes de /risk/{region_id}
# (ver aviso no docstring do modulo).
# ---------------------------------------------------------------------

@app.get("/risk/current")
def risco_atual_todas_regioes() -> list[dict]:
    """
    Retorna a ultima avaliacao persistida de cada regiao. Rapido, pois nao
    consulta nenhuma fonte de dados externa nem recalcula nada: le direto
    do historico salvo no banco. Usado pelo painel web para carregar o
    estado do sistema quase instantaneamente ao abrir a pagina; depois
    disso, o painel passa a receber atualizacoes via /ws.
    """
    return _database.ultimas_avaliacoes()


@app.get("/risk/trajectory")
async def obter_trajetoria_risco_todas_regioes() -> dict[str, dict[str, dict]]:
    """
    Linha do tempo preditiva de TODAS as regioes monitoradas, em uma unica
    chamada. Mais pesado que a versao por regiao (uma consulta as fontes de
    dados publicas por regiao), pensado para ser disparado explicitamente
    quando o usuario abre o controle de linha do tempo no painel — nao para
    ser consultado em polling automatico.
    """
    regioes = load_regions()

    def _calcular_todas() -> dict[str, dict[str, dict]]:
        resultado: dict[str, dict[str, dict]] = {}
        for regiao in regioes:
            trajetoria = avaliar_trajetoria_regiao(regiao)
            if trajetoria is not None:
                resultado[regiao.id] = _trajetoria_para_dict(trajetoria)
        return resultado

    return await run_in_threadpool(_calcular_todas)


# ---------------------------------------------------------------------
# Rotas parametrizadas sob /risk/... — a partir daqui.
# ---------------------------------------------------------------------

@app.get("/risk/{region_id}")
async def obter_risco(region_id: str) -> dict:
    regioes = {regiao.id: regiao for regiao in load_regions()}
    regiao = regioes.get(region_id)
    if regiao is None:
        raise HTTPException(status_code=404, detail=f"Regiao '{region_id}' nao encontrada.")

    # A busca as fontes de dados publicas e uma operacao de rede bloqueante;
    # executa-la em uma threadpool evita travar o event loop e, com isso,
    # as conexoes de tempo real (websocket) de outros usuarios conectados
    # ao mesmo tempo.
    avaliacao = await run_in_threadpool(avaliar_regiao, regiao)
    _database.salvar_avaliacao(avaliacao)
    gerenciador.emitir({"tipo": "risco_atualizado", "dados": avaliacao.to_dict()})
    return avaliacao.to_dict()


@app.get("/risk/{region_id}/trajectory")
async def obter_trajetoria_risco(region_id: str) -> dict[str, dict]:
    """
    Linha do tempo preditiva de uma unica regiao: a avaliacao de risco
    calculada para "agora" e para +12h, +24h, +48h e +72h, com base no
    mesmo forecast meteorologico ja disponivel hoje (ver
    aigis.monitor.avaliar_trajetoria_regiao). Nao persiste no historico
    nem emite eventos de tempo real — e uma consulta exploratoria sob
    demanda, nao parte do ciclo automatico de monitoramento.

    Esta rota tem dois segmentos apos /risk/ (region_id e "trajectory"),
    entao nao conflita com /risk/{region_id} (um segmento so) nem com
    /risk/current ou /risk/trajectory (tambem um segmento so) — pode ficar
    depois delas sem risco de shadowing.
    """
    regioes = {regiao.id: regiao for regiao in load_regions()}
    regiao = regioes.get(region_id)
    if regiao is None:
        raise HTTPException(status_code=404, detail=f"Regiao '{region_id}' nao encontrada.")

    trajetoria = await run_in_threadpool(avaliar_trajetoria_regiao, regiao)
    if trajetoria is None:
        raise HTTPException(
            status_code=503,
            detail="Fonte de dados meteorologicos indisponivel para calcular a linha do tempo.",
        )
    return _trajetoria_para_dict(trajetoria)


def _regiao_ou_404(region_id: str) -> Region:
    regiao = {r.id: r for r in load_regions()}.get(region_id)
    if regiao is None:
        raise HTTPException(status_code=404, detail=f"Regiao '{region_id}' nao encontrada.")
    return regiao


@app.get("/risk/{region_id}/hyperlocal")
async def obter_alerta_hiperlocal(region_id: str) -> dict:
    """
    Alerta hiperlocal da regiao: terreno imediato (declividade e aspecto da
    vertente a partir de elevacao real), Time-to-Isolation da rota de saida e
    mensagem em linguagem natural. Modulo opcional: sem networkx/OSMnx, ou sem
    elevacao disponivel, devolve `aviso` explicando o que nao foi calculado em
    vez de falhar ou de inventar um resultado. `alerta_hiperlocal` e null
    quando nao ha motivo real para alertar (supressao anti-fadiga).
    """
    regiao = _regiao_ou_404(region_id)
    trajetoria = await run_in_threadpool(avaliar_trajetoria_regiao, regiao)
    if trajetoria is None:
        raise HTTPException(status_code=503, detail="Fonte de dados meteorologicos indisponivel.")
    analise = await run_in_threadpool(analisar_ponto, regiao, trajetoria)
    return {"region_id": region_id, **analise.to_dict()}


@app.get("/risk/{region_id}/offline-bundle")
async def obter_bundle_offline(region_id: str, horas: int = 12, incluir_rotas: bool = True) -> dict:
    """
    Bundle compacto para o modo desconectado (ver aigis/offline_engine.py): os
    checkpoints de risco da linha do tempo preditiva + a curva horaria das
    proximas `horas` horas (1 a 72, padrao 12). Com `incluir_rotas`, embute
    tambem o horizonte de isolamento e o alerta hiperlocal; o horizonte so
    entra quando vem de malha viaria REAL (nunca da grade sintetica).
    """
    regiao = _regiao_ou_404(region_id)
    horas = max(1, min(horas, 72))

    def _montar() -> Optional[dict]:
        trajetoria = avaliar_trajetoria_regiao(regiao)
        if trajetoria is None:
            return None
        curva = fetch_curva_offline(regiao, horas=horas)
        if curva is None:
            return None
        isolamento_horas = None
        alerta = None
        if incluir_rotas:
            analise = analisar_ponto(regiao, trajetoria)
            isolamento_horas = analise.isolamento_horas_confiavel
            alerta = analise.alerta.to_dict() if analise.alerta else None
        return montar_bundle_offline(
            regiao, trajetoria, curva, isolamento_horas=isolamento_horas, alerta_hiperlocal=alerta
        )

    bundle = await run_in_threadpool(_montar)
    if bundle is None:
        raise HTTPException(status_code=503, detail="Fonte de dados meteorologicos indisponivel.")
    return bundle


@app.post("/monitor/run-once")
async def executar_ciclo_agora() -> dict:
    """
    Dispara imediatamente um ciclo completo de monitoramento sobre todas as
    regioes cadastradas, fora do intervalo normal do Scheduler. Cada
    avaliacao concluida e transmitida em tempo real via /ws assim que fica
    pronta, e nao apenas ao final do ciclo inteiro.
    """
    resultados = await run_in_threadpool(executar_ciclo)
    total_alertas = sum(len(alertas) for _, alertas in resultados)
    return {
        "regioes_avaliadas": len(resultados),
        "alertas_despachados": total_alertas,
        "executado_em": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/alerts/active")
def alertas_ativos(janela_horas: int = 72) -> list[dict]:
    return _database.alertas_ativos(janelas_horas=janela_horas)


@app.get("/alerts/history")
def historico_alertas(region_id: Optional[str] = None, limite: int = 100) -> list[dict]:
    return _database.historico_alertas(region_id=region_id, limite=limite)


@app.get("/risk-history/{region_id}")
def historico_risco(region_id: str, limite: int = 50) -> list[dict]:
    return _database.historico_regiao(region_id=region_id, limite=limite)


@app.websocket("/ws")
async def canal_tempo_real(websocket: WebSocket) -> None:
    """
    Canal de tempo real do painel web. Ao conectar, o cliente comeca a
    receber, sem precisar solicitar, um evento por avaliacao de risco
    recalculada (`{"tipo": "risco_atualizado", ...}`) e um evento por
    alerta despachado (`{"tipo": "alerta", ...}`), assim que cada um
    acontece em qualquer parte do sistema (Scheduler ou chamadas sob
    demanda de qualquer usuario).
    """
    await gerenciador.conectar(websocket)
    try:
        while True:
            # O canal e primariamente de saida (servidor -> cliente); o
            # cliente nao precisa enviar nada, mas mantemos a leitura para
            # detectar a desconexao imediatamente.
            await websocket.receive_text()
    except WebSocketDisconnect:
        gerenciador.desconectar(websocket)


# Serve o painel web estatico (static/index.html e demais arquivos) na raiz.
# Registrado por ultimo, para que as rotas de API acima tenham prioridade
# sobre qualquer caminho de mesmo nome dentro do diretorio estatico.
if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="painel")
