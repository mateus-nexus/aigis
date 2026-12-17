"""
Comportamento dos endpoints /risk/{id}/offline-bundle e /risk/{id}/hyperlocal
(aigis/api.py). Chama os handlers diretamente, com a camada de dados
substituida por falsos — sem rede e sem servidor.

Requer fastapi (real ou o stub de validacao). Sem ele o teste avisa e nao
valida nada, em vez de passar em silencio.
"""

import asyncio
import os
import sys
from datetime import datetime, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    import aigis.api as api
    from fastapi import HTTPException
except ImportError:  # pragma: no cover
    api = None

from aigis.aggregator import agregar_riscos  # noqa: E402
from aigis.config import Region  # noqa: E402
from aigis.hyperlocal_alert import gerar_alerta_hiperlocal  # noqa: E402
from aigis.offline_engine import estimar_risco_offline  # noqa: E402
from aigis.resilience_service import AnalisePonto  # noqa: E402
from aigis.risk_models import RiskScore, calcular_risco_enchente  # noqa: E402
from aigis.route_resilience import ResultadoIsolamento  # noqa: E402

REGIAO = Region(id="r_api", nome="Regiao API, Sao Paulo", latitude=-23.5, longitude=-46.6)


def _trajetoria():
    def av(e):
        return agregar_riscos("r_api", REGIAO.nome, [calcular_risco_enchente(10.0, 0.1, 0.1, 0.1, 10.0), RiskScore("tempestade", e, True, "", {})])
    return {0: av(20.0), 12: av(40.0), 24: av(80.0), 48: av(80.0), 72: av(60.0)}


def _curva(n=12):
    return [{"t": f"2026-10-08T{12 + i:02d}:00:00+00:00", "precip_mm": 1.0, "vento_kmh": 20.0, "temp_c": 25.0} for i in range(n)]


def _analise(sintetico=False, horizonte=24):
    iso = ResultadoIsolamento("r_api", "o", horizonte, None, "Rua Real", {0: False, 24: True}, sintetico)
    alerta = gerar_alerta_hiperlocal(REGIAO, {}, _trajetoria(), iso)
    return AnalisePonto(iso, alerta, 100.0, "grade_sintetica" if sintetico else "osmnx", None)


def _rodar(corotina):
    return asyncio.run(corotina)


def _com_dados(analise=None, trajetoria="padrao", curva="padrao"):
    traj = _trajetoria() if trajetoria == "padrao" else trajetoria
    crv = _curva() if curva == "padrao" else curva
    return (
        patch.object(api, "load_regions", lambda: [REGIAO]),
        patch.object(api, "avaliar_trajetoria_regiao", lambda r, *a, **k: traj),
        patch.object(api, "fetch_curva_offline", lambda r, horas=12: crv if crv is None else crv[:horas]),
        patch.object(api, "analisar_ponto", lambda r, t, *a, **k: analise or _analise()),
    )


def _executar(corpo, **patches):
    ps = _com_dados(**patches)
    for p in ps:
        p.start()
    try:
        return corpo()
    finally:
        for p in ps:
            p.stop()


def test_bundle_completo_e_utilizavel_pelo_motor_offline():
    if api is None:
        print("AVISO: fastapi indisponivel — endpoints NAO foram validados.")
        return
    bundle = _executar(lambda: _rodar(api.obter_bundle_offline("r_api")))
    assert bundle["region_id"] == "r_api"
    assert [c["h"] for c in bundle["checkpoints"]] == [0, 12, 24, 48, 72]
    assert bundle["isolamento_horas"] == 24
    assert bundle["alerta_hiperlocal"] is not None
    assert len(bundle["curva_horaria"]) == 12
    # o que o servidor entrega precisa ser consumivel pelo motor, sem adaptacao
    gerado = datetime.fromisoformat(bundle["gerado_em"])
    estimativa = estimar_risco_offline(bundle, gerado)
    assert estimativa["isolamento"]["horizonte_h"] == 24


def test_bundle_sem_rotas_nao_chama_o_modulo_de_rotas():
    if api is None:
        return
    chamado = {"n": 0}

    def espiao(r, t, *a, **k):
        chamado["n"] += 1
        return _analise()

    ps = _com_dados()
    for p in ps:
        p.start()
    with patch.object(api, "analisar_ponto", espiao):
        try:
            bundle = _rodar(api.obter_bundle_offline("r_api", incluir_rotas=False))
        finally:
            for p in ps:
                p.stop()
    assert chamado["n"] == 0
    assert bundle["isolamento_horas"] is None and bundle["alerta_hiperlocal"] is None


def test_bundle_nunca_embute_isolamento_de_malha_sintetica():
    if api is None:
        return
    bundle = _executar(lambda: _rodar(api.obter_bundle_offline("r_api")), analise=_analise(sintetico=True))
    assert bundle["isolamento_horas"] is None, "grade sintetica nao e dado do mundo"


def test_horas_e_limitado_a_72():
    if api is None:
        return
    visto = {}

    def curva_espia(r, horas=12):
        visto["horas"] = horas
        return _curva()

    ps = _com_dados()
    for p in ps:
        p.start()
    with patch.object(api, "fetch_curva_offline", curva_espia):
        try:
            _rodar(api.obter_bundle_offline("r_api", horas=500))
            assert visto["horas"] == 72
            _rodar(api.obter_bundle_offline("r_api", horas=0))
            assert visto["horas"] == 1
        finally:
            for p in ps:
                p.stop()


def test_fonte_meteorologica_indisponivel_vira_503_e_regiao_inexistente_404():
    if api is None:
        return
    for kwargs in ({"trajetoria": None}, {"curva": None}):
        try:
            _executar(lambda: _rodar(api.obter_bundle_offline("r_api")), **kwargs)
            assert False, "deveria ter levantado 503"
        except HTTPException as e:
            assert e.status_code == 503
    try:
        _executar(lambda: _rodar(api.obter_bundle_offline("nao_existe")))
        assert False, "deveria ter levantado 404"
    except HTTPException as e:
        assert e.status_code == 404


def test_endpoint_hyperlocal_devolve_analise_ou_aviso():
    if api is None:
        return
    resp = _executar(lambda: _rodar(api.obter_alerta_hiperlocal("r_api")))
    assert resp["region_id"] == "r_api"
    assert resp["isolamento"]["horizonte_isolamento_horas"] == 24
    assert resp["alerta_hiperlocal"]["nivel_operacional"] in ("LARANJA", "VERMELHO")

    sem_modulo = AnalisePonto(None, None, 0.0, None, "networkx nao esta instalado.")
    resp2 = _executar(lambda: _rodar(api.obter_alerta_hiperlocal("r_api")), analise=sem_modulo)
    assert resp2["aviso"] == "networkx nao esta instalado."
    assert resp2["alerta_hiperlocal"] is None
