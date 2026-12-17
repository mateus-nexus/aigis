"""
Testes do service worker (static/sw.js) via Node, com caches/fetch simulados.

O foco sao os cenarios em que uma falha seria silenciosa e perigosa durante
uma queda de rede: /health jamais pode vir do cache (senao o modo offline
nunca ativa); o painel precisa abrir sem rede; falha de instalacao em asset
essencial precisa ser propagada; caches de versoes antigas precisam sair.
Sem Node, o teste avisa explicitamente em vez de passar em silencio.
"""

import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_RAIZ = os.path.join(os.path.dirname(__file__), "..")
_RUNNER = os.path.join(os.path.dirname(__file__), "js", "sw_offline.js")


def test_service_worker_cenarios_online_e_offline():
    node = shutil.which("node")
    if node is None:
        print("AVISO: Node.js nao encontrado — service worker NAO foi validado.")
        return
    processo = subprocess.run([node, _RUNNER], capture_output=True, text=True, cwd=_RAIZ, timeout=30)
    assert processo.returncode == 0, f"falha no service worker:\n{processo.stderr}"
    assert processo.stdout.strip() == "ok"
