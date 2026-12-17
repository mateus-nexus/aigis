"""
Ponto de entrada de linha de comando do A.I.GIS.

Uso:
    python3 -m aigis.main run-once
    python3 -m aigis.main monitor --interval-minutes 30
    python3 -m aigis.main serve --host 0.0.0.0 --port 8000 [--with-scheduler]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading

from aigis.config import load_regions
from aigis.monitor import executar_ciclo


def _configurar_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def comando_run_once(_args: argparse.Namespace) -> None:
    regioes = load_regions()
    if not regioes:
        print("Nenhuma regiao configurada em regions.yaml.")
        return

    resultados = executar_ciclo(regions=regioes)
    for avaliacao, alertas in resultados:
        print("=" * 78)
        print(json.dumps(avaliacao.to_dict(), ensure_ascii=False, indent=2))
        if alertas:
            print(f"-> {len(alertas)} alerta(s) despachado(s) para {avaliacao.region_nome}.")


def comando_monitor(args: argparse.Namespace) -> None:
    from aigis.scheduler import Scheduler

    scheduler = Scheduler(intervalo_minutos=args.interval_minutes)
    print(
        f"A.I.GIS - monitoramento continuo iniciado. "
        f"Intervalo: {args.interval_minutes} minuto(s). Pressione Ctrl+C para interromper."
    )
    try:
        scheduler.iniciar(bloqueante=True)
    except KeyboardInterrupt:
        scheduler.parar()
        print("Monitoramento interrompido pelo usuario.")


def comando_serve(args: argparse.Namespace) -> None:
    try:
        import uvicorn
    except ImportError:
        print(
            "A dependencia 'uvicorn' nao esta instalada. Execute: "
            "pip install -r requirements.txt",
            file=sys.stderr,
        )
        sys.exit(1)

    if args.with_scheduler:
        from aigis.scheduler import Scheduler

        scheduler = Scheduler(intervalo_minutos=args.interval_minutes)
        thread_agendador = threading.Thread(
            target=scheduler.iniciar, kwargs={"bloqueante": True}, daemon=True
        )
        thread_agendador.start()

    uvicorn.run("aigis.api:app", host=args.host, port=args.port, log_level="info")


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aigis", description="A.I.GIS - Sistema de antecipacao de catastrofes.")
    subparsers = parser.add_subparsers(dest="comando", required=True)

    parser_run_once = subparsers.add_parser("run-once", help="Executa um unico ciclo de avaliacao.")
    parser_run_once.set_defaults(func=comando_run_once)

    parser_monitor = subparsers.add_parser("monitor", help="Executa o monitoramento continuo.")
    parser_monitor.add_argument("--interval-minutes", type=int, default=30)
    parser_monitor.set_defaults(func=comando_monitor)

    parser_serve = subparsers.add_parser("serve", help="Inicia a API REST.")
    parser_serve.add_argument("--host", type=str, default="127.0.0.1")
    parser_serve.add_argument("--port", type=int, default=8000)
    parser_serve.add_argument("--with-scheduler", action="store_true")
    parser_serve.add_argument("--interval-minutes", type=int, default=30)
    parser_serve.set_defaults(func=comando_serve)

    return parser


def main() -> None:
    _configurar_logging()
    parser = construir_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
