"""
Paridade Python/JavaScript do motor offline.

Executa static/offline-engine.js (via Node) sobre os mesmos vetores de
tests/fixtures/offline_vectors.json usados em test_offline_engine.py e
compara com os valores esperados, calculados a mao. Se alguem alterar a
logica de uma das implementacoes sem alterar a outra, este teste falha.

Requer Node.js no PATH. Sem Node, o teste NAO consegue validar nada e
avisa explicitamente (em vez de passar em silencio).
"""

import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_RAIZ = os.path.join(os.path.dirname(__file__), "..")
_VETORES = os.path.join(os.path.dirname(__file__), "fixtures", "offline_vectors.json")
_RUNNER = os.path.join(os.path.dirname(__file__), "js", "estimar_vetores.js")


def _valor_por_caminho(dados, caminho):
    atual = dados
    for parte in caminho.split("."):
        if atual is None:
            return None
        atual = atual[parte]
    return atual


def test_motor_javascript_bate_com_os_vetores_calculados_a_mao():
    node = shutil.which("node")
    if node is None:
        print("AVISO: Node.js nao encontrado — paridade JS NAO foi validada neste ambiente.")
        return
    processo = subprocess.run([node, _RUNNER], capture_output=True, text=True, cwd=_RAIZ, timeout=30)
    assert processo.returncode == 0, f"runner Node falhou: {processo.stderr}"
    resultados = json.loads(processo.stdout)

    with open(_VETORES, encoding="utf-8") as f:
        vetores = json.load(f)
    for caso in vetores["casos"]:
        resultado = resultados[caso["nome"]]
        for caminho, esperado in caso["esperado"].items():
            obtido = _valor_por_caminho(resultado, caminho)
            if isinstance(esperado, float):
                assert obtido is not None and abs(obtido - esperado) < 0.05, (
                    f"[JS:{caso['nome']}] {caminho}: esperado {esperado}, obtido {obtido}"
                )
            else:
                assert obtido == esperado, f"[JS:{caso['nome']}] {caminho}: esperado {esperado!r}, obtido {obtido!r}"
