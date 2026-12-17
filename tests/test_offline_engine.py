"""
Testes do motor offline (aigis/offline_engine.py) e da curva horaria
compacta (aigis/data_sources.py).

Os mesmos vetores de tests/fixtures/offline_vectors.json sao executados
tambem contra a implementacao JavaScript (tests/test_offline_engine_js.py).
Os valores esperados foram calculados a mao, nao gerados por nenhuma das
duas implementacoes — cada uma e validada contra a matematica, e nao
contra a outra.
"""

import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from aigis.aggregator import agregar_riscos  # noqa: E402
from aigis.config import Region  # noqa: E402
from aigis.data_sources import _indice_hora_corrente, compactar_curva_horaria  # noqa: E402
from aigis.offline_engine import estimar_risco_offline, montar_bundle_offline  # noqa: E402
from aigis.risk_models import calcular_risco_enchente, calcular_risco_tempestade  # noqa: E402

_CAMINHO_VETORES = os.path.join(os.path.dirname(__file__), "fixtures", "offline_vectors.json")


def _valor_por_caminho(dados, caminho):
    atual = dados
    for parte in caminho.split("."):
        if atual is None:
            return None
        atual = atual[parte]
    return atual


def test_vetores_compartilhados_batem_com_a_matematica_calculada_a_mao():
    with open(_CAMINHO_VETORES, encoding="utf-8") as f:
        vetores = json.load(f)
    for caso in vetores["casos"]:
        bundle = vetores["bundles"][caso["bundle"]]
        agora = datetime.fromisoformat(caso["agora"])
        resultado = estimar_risco_offline(bundle, agora)
        for caminho, esperado in caso["esperado"].items():
            obtido = _valor_por_caminho(resultado, caminho)
            if isinstance(esperado, float):
                assert obtido is not None and abs(obtido - esperado) < 0.05, (
                    f"[{caso['nome']}] {caminho}: esperado {esperado}, obtido {obtido}"
                )
            else:
                assert obtido == esperado, f"[{caso['nome']}] {caminho}: esperado {esperado!r}, obtido {obtido!r}"


def test_toda_saida_declara_fidelidade_reduzida():
    with open(_CAMINHO_VETORES, encoding="utf-8") as f:
        vetores = json.load(f)
    resultado = estimar_risco_offline(vetores["bundles"]["base"], datetime(2026, 10, 8, 12, 0, tzinfo=timezone.utc))
    assert resultado["fidelidade"] == "reduzida"


def test_montar_bundle_offline_e_compacto_e_serializavel():
    regiao = Region(id="r", nome="Regiao", latitude=-23.5, longitude=-46.6)
    trajetoria = {
        h: agregar_riscos(
            "r", "Regiao",
            [calcular_risco_enchente(20.0 + h, 0.2, 0.2, 0.2, 30.0), calcular_risco_tempestade(30.0, 2.0, 600.0)],
        )
        for h in (0, 12, 24, 48, 72)
    }
    curva = [{"t": f"2026-10-08T{12 + i:02d}:00:00+00:00", "precip_mm": 1.0, "vento_kmh": 20.0, "temp_c": 25.0} for i in range(12)]
    bundle = montar_bundle_offline(regiao, trajetoria, curva, gerado_em=datetime(2026, 10, 8, 12, 0, tzinfo=timezone.utc))

    texto = json.dumps(bundle, separators=(",", ":"))
    assert len(texto) < 8000, f"bundle deveria ser ultraleve, mas tem {len(texto)} bytes"
    assert [c["h"] for c in bundle["checkpoints"]] == [0, 12, 24, 48, 72]
    assert set(bundle["limiares"]) >= {"baixo_max", "moderado_max", "alto_max", "chuva_forte_mm_h"}

    # Round-trip: o que o dispositivo le de volta do disco precisa ser utilizavel pelo motor.
    reidratado = json.loads(texto)
    resultado = estimar_risco_offline(reidratado, datetime(2026, 10, 8, 18, 0, tzinfo=timezone.utc))
    assert resultado["nivel"] in ("BAIXO", "MODERADO", "ALTO", "CRITICO")
    assert resultado["decorrido_h"] == 6.0


def test_indice_hora_corrente_usa_o_piso_e_nao_o_arredondamento():
    timestamps = ["2026-10-08T14:00", "2026-10-08T15:00", "2026-10-08T16:00"]
    # 14h40: a hora mais proxima seria 15h, mas a hora que cobre "agora" e a de 14h.
    assert _indice_hora_corrente(timestamps, datetime(2026, 10, 8, 14, 40, tzinfo=timezone.utc)) == 0
    assert _indice_hora_corrente(timestamps, datetime(2026, 10, 8, 15, 0, tzinfo=timezone.utc)) == 1
    assert _indice_hora_corrente(timestamps, datetime(2026, 10, 8, 16, 59, tzinfo=timezone.utc)) == 2


def test_compactar_curva_horaria_gera_n_pontos_e_preserva_none():
    hourly = {
        "time": [f"2026-10-08T{h:02d}:00" for h in range(10, 20)],
        "precipitation": [0.0, 1.26, None, 3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        "wind_gusts_10m": [10.0] * 10,
        "temperature_2m": [22.0] * 10,
    }
    curva = compactar_curva_horaria(hourly, 1, 4)
    assert len(curva) == 4
    assert curva[0]["t"] == "2026-10-08T11:00:00+00:00"
    assert curva[0]["precip_mm"] == 1.3  # arredondado a 1 casa
    assert curva[1]["precip_mm"] is None  # ausente continua "nao sei", nao vira 0
    assert curva[2]["precip_mm"] == 3.0


def test_compactar_curva_horaria_nao_estoura_o_fim_da_serie():
    hourly = {"time": ["2026-10-08T10:00", "2026-10-08T11:00"], "precipitation": [1.0, 2.0],
              "wind_gusts_10m": [5.0, 6.0], "temperature_2m": [20.0, 21.0]}
    assert len(compactar_curva_horaria(hourly, 0, 12)) == 2
