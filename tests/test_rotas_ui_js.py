"""
Bloco "Rotas de saida e alagamento" do painel (static/rotas-ui.js), via Node.

Cobre cada estado visual; o escape de texto vindo do OpenStreetMap (editavel por
qualquer pessoa: nomes de rua nao podem virar HTML); a regra de que nenhuma
combinacao de dados afirma que a rota esta livre; e o gerenciador de requisicoes
(cache, sem duplicar, erro HTTP, corpo nao-JSON, excecao de rede, timeout).
Sem Node, o teste avisa em vez de passar em silencio.
"""

import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_RAIZ = os.path.join(os.path.dirname(__file__), "..")
_RUNNER = os.path.join(os.path.dirname(__file__), "js", "rotas_ui.js")


def test_bloco_de_rotas_do_painel():
    node = shutil.which("node")
    if node is None:
        print("AVISO: Node.js nao encontrado — bloco de rotas NAO foi validado.")
        return
    env = dict(os.environ, TZ="UTC")  # a hora exibida e local; fixa o fuso para o teste ser deterministico
    processo = subprocess.run([node, _RUNNER], capture_output=True, text=True, cwd=_RAIZ, timeout=30, env=env)
    assert processo.returncode == 0, f"falha no bloco de rotas:\n{processo.stderr}"
    assert processo.stdout.strip() == "ok"
