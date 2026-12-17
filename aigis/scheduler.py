"""
Agendador de execucao continua do A.I.GIS.

Executa aigis.monitor.executar_ciclo em um intervalo fixo, indefinidamente,
registrando um resumo de cada ciclo. Implementado com a biblioteca padrao
(threading + time), sem dependencias externas de agendamento, para manter
o sistema leve e facil de auditar.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone

from aigis.alerting import AlertManager
from aigis.config import load_regions
from aigis.database import Database
from aigis.monitor import executar_ciclo

logger = logging.getLogger("aigis.scheduler")


class Scheduler:
    def __init__(self, intervalo_minutos: int = 30) -> None:
        self.intervalo_segundos = max(60, intervalo_minutos * 60)
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self.database = Database()
        self.alert_manager = AlertManager()

    def _loop(self) -> None:
        while not self._parar.is_set():
            inicio = datetime.now(timezone.utc)
            logger.info("Iniciando ciclo de monitoramento A.I.GIS em %s", inicio.isoformat())
            try:
                regioes = load_regions()
                resultados = executar_ciclo(
                    regions=regioes,
                    database=self.database,
                    alert_manager=self.alert_manager,
                )
                total_alertas = sum(len(alertas) for _, alertas in resultados)
                logger.info(
                    "Ciclo concluido: %d regioes avaliadas, %d alertas despachados.",
                    len(resultados),
                    total_alertas,
                )
            except Exception as exc:  # noqa: BLE001 - o agendador nunca deve encerrar por falha de um ciclo
                logger.error("Erro nao tratado durante o ciclo de monitoramento: %s", exc)

            self._parar.wait(self.intervalo_segundos)

    def iniciar(self, bloqueante: bool = True) -> None:
        if bloqueante:
            self._loop()
        else:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def parar(self) -> None:
        self._parar.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
