"""
Testes das partes puras da interface offline (static/offline-ui.js): decisao
de alerta sonoro, formatacao de idade/contagem regressiva, armazenamento local
(incluindo JSON corrompido e cota cheia) e histerese da deteccao de conexao.
Executados via Node em um contexto vm que imita o navegador. Sem Node, o
teste avisa explicitamente em vez de passar em silencio.
"""

import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_RAIZ = os.path.join(os.path.dirname(__file__), "..")
_RUNNER = os.path.join(os.path.dirname(__file__), "js", "ui_offline.js")


def test_interface_offline_logica_pura():
    node = shutil.which("node")
    if node is None:
        print("AVISO: Node.js nao encontrado — logica da interface offline NAO foi validada.")
        return
    processo = subprocess.run([node, _RUNNER], capture_output=True, text=True, cwd=_RAIZ, timeout=30)
    assert processo.returncode == 0, f"falha na logica da interface offline:\n{processo.stderr}"
    assert processo.stdout.strip() == "ok"
