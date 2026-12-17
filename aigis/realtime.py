"""
Camada de tempo real do A.I.GIS.

Implementa um barramento de eventos via WebSocket para que o painel web
receba atualizacoes de risco e alertas assim que forem calculadas, sem
depender de polling do navegador em intervalos fixos.

Este modulo precisa funcionar corretamente quando chamado de dois
contextos diferentes:

    1. De dentro do event loop assincrono do FastAPI/uvicorn (por exemplo,
       quando a API atende a uma chamada de recalculo sob demanda).
    2. De uma thread sincrona separada, como o Scheduler
       (aigis/scheduler.py), que roda o ciclo continuo de monitoramento
       fora do event loop principal.

`emitir()` cobre os dois casos: ela agenda a entrega da mensagem no loop
principal via `asyncio.run_coroutine_threadsafe`, que e seguro de chamar a
partir de qualquer thread.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional

from fastapi import WebSocket

logger = logging.getLogger("aigis.realtime")


class GerenciadorTempoReal:
    def __init__(self) -> None:
        self._conexoes: set[WebSocket] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def registrar_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Chamado uma vez na inicializacao da API, para guardar o event loop principal."""
        self._loop = loop

    async def conectar(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._conexoes.add(websocket)
        logger.info("Cliente de tempo real conectado. Total ativo: %d", len(self._conexoes))

    def desconectar(self, websocket: WebSocket) -> None:
        self._conexoes.discard(websocket)
        logger.info("Cliente de tempo real desconectado. Total ativo: %d", len(self._conexoes))

    def total_conectados(self) -> int:
        return len(self._conexoes)

    async def _broadcast(self, evento: dict[str, Any]) -> None:
        mensagem = json.dumps(evento, ensure_ascii=False)
        desconectados: list[WebSocket] = []
        for conexao in list(self._conexoes):
            try:
                await conexao.send_text(mensagem)
            except Exception as exc:  # noqa: BLE001 - conexao pode ter caido a qualquer momento
                logger.debug("Falha ao enviar evento a um cliente, removendo conexao: %s", exc)
                desconectados.append(conexao)
        for conexao in desconectados:
            self._conexoes.discard(conexao)

    def emitir(self, evento: dict[str, Any]) -> None:
        """
        Agenda o envio do evento para todos os clientes conectados no
        momento. Seguro para chamar tanto de dentro do event loop
        assincrono quanto de uma thread separada.
        """
        if self._loop is None or not self._conexoes:
            return
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(evento), self._loop)
        except RuntimeError as exc:
            logger.warning("Falha ao agendar broadcast de tempo real: %s", exc)


# Instancia unica compartilhada por toda a aplicacao.
gerenciador = GerenciadorTempoReal()
