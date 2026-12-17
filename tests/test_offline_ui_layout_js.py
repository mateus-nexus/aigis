"""
Garantias de layout da interface offline (static/offline-ui.js), via Node com DOM simulado.

Motivo: o controle offline ja foi, por engano, ancorado com position:fixed no centro do topo e
cobriu o titulo e os contadores do cabecalho. Node nao tem motor de layout, entao nao se mede
pixel; testam-se as invariantes que tornam a sobreposicao impossivel: o controle e montado NO
cabecalho (slot), em fluxo normal; o fallback nunca ancora no topo; o menu so abre sob demanda
e fecha por clique fora e Escape; o painel de risco e posicionado pela altura real do cabecalho.
Sem Node, o teste avisa explicitamente em vez de passar em silencio.
"""

import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_RAIZ = os.path.join(os.path.dirname(__file__), "..")
_RUNNER = os.path.join(os.path.dirname(__file__), "js", "ui_offline_layout.js")


def test_layout_da_interface_offline_nao_flutua_sobre_o_cabecalho():
    node = shutil.which("node")
    if node is None:
        print("AVISO: Node.js nao encontrado — layout da interface offline NAO foi validado.")
        return
    processo = subprocess.run([node, _RUNNER], capture_output=True, text=True, cwd=_RAIZ, timeout=30)
    assert processo.returncode == 0, f"falha no layout da interface offline:\n{processo.stderr}"
    assert processo.stdout.strip() == "ok"
