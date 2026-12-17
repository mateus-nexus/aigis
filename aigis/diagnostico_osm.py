"""
aigis/diagnostico_osm.py — verifica, de ponta a ponta, o pipeline de rotas e
alagamento com DADOS REAIS do OpenStreetMap e da API de elevacao.

Uso:
    python -m aigis.diagnostico_osm caraguatatuba_br
    python -m aigis.diagnostico_osm sao_paulo_br --raio-km 1.0
    python -m aigis.diagnostico_osm --lat -23.62 --lon -45.41 --nome "Meu ponto"

Por que existe: em producao o modulo de rotas cai, sem alarde, para uma grade
sintetica quando o OSMnx falha. Isso e o comportamento certo para nao derrubar a
API, mas e o pior possivel para TESTAR: quem testa acredita ter validado o
OpenStreetMap quando validou a grade. Aqui o fallback fica DESLIGADO
(`exigir_real=True`): sem malha real, o diagnostico falha e diz por que.

A chuva e SIMULADA por padrao (enchente critica a partir de +12h), para exercitar
o pipeline de alagamento e de corte de rota mesmo num dia de tempo bom. Por isso
o alerta impresso NAO e uma previsao real; o relatorio avisa. Use
`--usar-previsao-real` para rodar com a previsao de hoje.

Codigos de saida: 0 = todas as verificacoes criticas passaram; 1 = alguma falhou;
2 = pre-requisito ausente (OSMnx nao instalado).
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, Optional

import aigis.resilience_service as rs
import aigis.route_resilience as rr
from aigis.aggregator import agregar_riscos
from aigis.config import Region, load_regions
from aigis.risk_models import RiskScore


@dataclass
class Verificacao:
    nome: str
    status: str  # "PASS", "FALHA", "AVISO" ou "PULADO"
    detalhe: str
    critica: bool = True
    dica: Optional[str] = None


def avaliar_verificacoes(r: dict[str, Any]) -> list[Verificacao]:
    """Traduz o que foi coletado em verificacoes com PASS/FALHA/AVISO e uma dica de correcao. Funcao pura."""
    v: list[Verificacao] = []

    if r.get("osmnx_instalado"):
        v.append(Verificacao("OSMnx instalado", "PASS", "importado com sucesso"))
    else:
        v.append(Verificacao(
            "OSMnx instalado", "FALHA", "o pacote osmnx nao esta instalado",
            dica="pip install -r requirements-optional.txt (OSMnx depende de GeoPandas/Shapely, que podem exigir "
                 "GDAL/GEOS no sistema; no Windows, prefira conda ou as rodas pre-compiladas).",
        ))
        return v

    malha = r.get("malha")
    if malha is None or not malha.get("ok"):
        erro = (malha or {}).get("erro") or "malha nao foi montada"
        v.append(Verificacao(
            "Malha viaria REAL do OpenStreetMap", "FALHA", erro,
            dica="Confira a internet e se o servico Overpass esta no ar (e publico e as vezes instavel: tente de "
                 "novo em alguns minutos). Se a mensagem citar o numero de nos, reduza --raio-km.",
        ))
        for nome in ("Nomes de via reais", "Elevacao (Open-Meteo)", "Corpos hidricos consultados",
                     "Alagamento avaliado", "Pipeline completo"):
            v.append(Verificacao(nome, "PULADO", "depende da malha real", critica=False))
        return v
    v.append(Verificacao("Malha viaria REAL do OpenStreetMap", "PASS",
                         f"{malha['nos']} nos, {malha['arestas']} arestas, montada em {malha.get('segundos', '?')} s"))

    pct = malha.get("pct_com_nome", 0.0)
    v.append(Verificacao(
        "Nomes de via reais", "PASS" if pct >= 50 else "AVISO", f"{pct:.0f}% das arestas tem nome no OpenStreetMap",
        critica=False,
        dica=None if pct >= 50 else "Poucas vias nomeadas: o alerta tera de omitir o nome da rua em muitos casos.",
    ))

    cob = (r.get("elevacao") or {}).get("cobertura_pct", 0.0)
    if cob >= 90:
        v.append(Verificacao("Elevacao (Open-Meteo)", "PASS", f"{cob:.0f}% das arestas com declividade"))
    elif cob >= 50:
        v.append(Verificacao("Elevacao (Open-Meteo)", "AVISO", f"so {cob:.0f}% das arestas com declividade",
                             dica="Parte das consultas de elevacao falhou; os resultados cobrem so parte da malha."))
    else:
        v.append(Verificacao("Elevacao (Open-Meteo)", "FALHA", f"apenas {cob:.0f}% das arestas com declividade",
                             dica="A API de elevacao falhou ou atingiu o limite de uso; aguarde ou reduza --raio-km."))

    agua = r.get("agua") or {}
    if agua.get("consultada"):
        n = agua.get("pontos") or 0
        v.append(Verificacao("Corpos hidricos consultados", "PASS",
                             f"{n} pontos amostrados" if n else "consulta ok; nenhuma agua mapeada no raio"))
    else:
        v.append(Verificacao("Corpos hidricos consultados", "FALHA", "a consulta de corpos hidricos falhou",
                             dica="Veja o log (Consulta de corpos hidricos falhou). Costuma ser Overpass fora do ar ou timeout."))

    alag = r.get("alagamento") or {}
    if alag.get("executada") and alag.get("completa"):
        v.append(Verificacao("Alagamento avaliado", "PASS",
                             f"completo (agua + fundo de vale); {alag.get('nos_suscetiveis', 0)} nos suscetiveis"))
    elif alag.get("executada"):
        v.append(Verificacao("Alagamento avaliado", "AVISO",
                             f"parcial; {alag.get('nos_suscetiveis', 0)} nos suscetiveis",
                             dica="Faltou agua com cota ou relevo local suficiente para detectar fundos de vale."))
    else:
        v.append(Verificacao("Alagamento avaliado", "FALHA", "alagamento nao foi avaliado",
                             dica="Sem corpos hidricos com cota nem relevo suficiente, nada foi marcado como suscetivel."))

    pipe = r.get("pipeline")
    if pipe is None:
        v.append(Verificacao("Pipeline completo", "PULADO", "elevacao insuficiente para rodar a analise", critica=False))
    elif pipe.get("ok"):
        v.append(Verificacao("Pipeline completo", "PASS", "analise de rotas e alerta hiperlocal executados"))
    else:
        v.append(Verificacao("Pipeline completo", "FALHA", pipe.get("aviso") or "analise nao executada"))
    return v


def trajetoria_forcada(region: Region) -> dict[int, Any]:
    """Trajetoria SIMULADA (enchente critica a partir de +12h) para exercitar o pipeline em dia de tempo bom."""
    def av(e: float):
        return agregar_riscos(region.id, region.nome,
                              [RiskScore("enchente", e, True, "", {}), RiskScore("tempestade", 10.0, True, "", {})])
    return {0: av(10.0), 12: av(90.0), 24: av(90.0), 48: av(90.0), 72: av(80.0)}


def coletar(region: Region, limiares: rr.LimiaresIsolamento, forcar_chuva: bool = True,
            saida: Callable[[str], None] = print) -> dict[str, Any]:
    """Executa os estagios com dados reais e devolve o que cada um produziu, sem nunca levantar excecao."""
    r: dict[str, Any] = {"osmnx_instalado": rr.OSMNX_DISPONIVEL, "chuva_simulada": forcar_chuva}
    if not r["osmnx_instalado"]:
        return r

    saida("Montando a malha viaria real e consultando elevacao e corpos hidricos "
          "(de 10 s a alguns minutos na primeira vez)...")
    t0 = time.time()
    try:
        grafo, origem, _seguros, cobertura, pontos_agua = rs.preparar_malha(region, None, limiares, True)
    except Exception as exc:  # noqa: BLE001 - o diagnostico existe para reportar a falha, nao para quebrar
        r["malha"] = {"ok": False, "erro": str(exc)}
        return r

    arestas = grafo.number_of_edges()
    com_nome = sum(1 for _u, _v, d in grafo.edges(data=True) if d.get("name"))
    r["malha"] = {
        "ok": grafo.graph.get("fonte") == "osmnx" and not grafo.graph.get("sintetico", False),
        "erro": None, "fonte": grafo.graph.get("fonte"), "nos": grafo.number_of_nodes(), "arestas": arestas,
        "pct_com_nome": (100.0 * com_nome / arestas) if arestas else 0.0, "segundos": round(time.time() - t0, 1),
    }
    r["elevacao"] = {"cobertura_pct": round(cobertura * 100.0, 1)}
    r["agua"] = {"consultada": pontos_agua is not None, "pontos": len(pontos_agua) if pontos_agua is not None else None}
    r["alagamento"] = dict(grafo.graph.get("alagamento", {}))
    r["origem_alagavel"] = bool(grafo.nodes[origem].get("suscetivel_alagamento"))
    if cobertura < rs.COBERTURA_MINIMA_DECLIVIDADE:
        return r

    try:
        if forcar_chuva:
            trajetoria = trajetoria_forcada(region)
        else:
            from aigis.monitor import avaliar_trajetoria_regiao
            trajetoria = avaliar_trajetoria_regiao(region)
            if trajetoria is None:
                r["pipeline"] = {"ok": False, "aviso": "previsao meteorologica indisponivel"}
                return r
        analise = rs.analisar_ponto(region, trajetoria, limiares=limiares, exigir_real=True)
        r["pipeline"] = {
            "ok": analise.isolamento is not None, "aviso": analise.aviso,
            "horizonte": analise.isolamento.horizonte_isolamento_horas if analise.isolamento else None,
            "motivos": analise.isolamento.motivos_isolamento if analise.isolamento else [],
            "sms": analise.alerta.mensagem_sms if analise.alerta else None,
            "detalhada": analise.alerta.mensagem_detalhada if analise.alerta else None,
        }
    except Exception as exc:  # noqa: BLE001
        r["pipeline"] = {"ok": False, "aviso": f"falha no pipeline: {exc}"}
    return r


def imprimir_relatorio(region: Region, limiares: rr.LimiaresIsolamento, r: dict[str, Any],
                       verificacoes: list[Verificacao], saida: Callable[[str], None] = print) -> None:
    saida("")
    saida("=== A.I.GIS - diagnostico com dados reais (OpenStreetMap + elevacao) ===")
    saida(f"Regiao: {region.nome} ({region.latitude:.4f}, {region.longitude:.4f}) | raio {limiares.raio_busca_km} km")
    saida("Chuva: SIMULADA (enchente critica a partir de +12h)" if r.get("chuva_simulada")
          else "Chuva: previsao real de hoje")
    saida("")
    for v in verificacoes:
        saida(f"[{v.status:<6}] {v.nome}: {v.detalhe}")
        if v.dica and v.status in ("FALHA", "AVISO"):
            saida(f"           -> {v.dica}")
    pipe = r.get("pipeline") or {}
    if pipe.get("ok"):
        saida("")
        h = pipe.get("horizonte")
        saida("Corte da rota: " + (f"em ate +{h}h (causa: {', '.join(pipe.get('motivos') or []) or 'nao identificada'})"
                                   if h is not None else "nenhum identificado nas proximas 72h (estimativa; nao e garantia)"))
        if pipe.get("sms"):
            saida(f"SMS: {pipe['sms']}")
        if r.get("chuva_simulada"):
            saida("ATENCAO: a chuva foi simulada para exercitar o pipeline. Este alerta NAO e uma previsao real.")
    falhas = [v for v in verificacoes if v.status == "FALHA" and v.critica]
    saida("")
    saida("RESULTADO: todas as verificacoes criticas passaram." if not falhas
          else f"RESULTADO: {len(falhas)} verificacao(oes) critica(s) com FALHA.")


def main(argv: Optional[list[str]] = None, saida: Callable[[str], None] = print) -> int:
    ap = argparse.ArgumentParser(prog="python -m aigis.diagnostico_osm", description=__doc__.split("\n\n")[0])
    ap.add_argument("regiao", nargs="?", help="id de uma regiao de regions.yaml (ex.: caraguatatuba_br, sao_paulo_br)")
    ap.add_argument("--lat", type=float)
    ap.add_argument("--lon", type=float)
    ap.add_argument("--nome", default="Ponto de diagnostico")
    ap.add_argument("--raio-km", type=float, default=1.0,
                    help="raio da malha; 1.0 e suficiente para o primeiro teste e evita centenas de chamadas de elevacao")
    ap.add_argument("--usar-previsao-real", action="store_true", help="usa a previsao de hoje em vez de simular chuva")
    args = ap.parse_args(argv)

    if args.lat is not None and args.lon is not None:
        region = Region(id="diagnostico", nome=args.nome, latitude=args.lat, longitude=args.lon)
    elif args.regiao:
        regioes = {r.id: r for r in load_regions()}
        if args.regiao not in regioes:
            saida(f"Regiao '{args.regiao}' nao encontrada. Disponiveis: {', '.join(sorted(regioes))}")
            return 1
        region = regioes[args.regiao]
    else:
        saida("Informe o id de uma regiao ou --lat e --lon.")
        return 1

    limiares = replace(rr.LimiaresIsolamento(), raio_busca_km=min(5.0, max(0.2, args.raio_km)))
    r = coletar(region, limiares, forcar_chuva=not args.usar_previsao_real, saida=saida)
    verificacoes = avaliar_verificacoes(r)
    imprimir_relatorio(region, limiares, r, verificacoes, saida)
    if not r["osmnx_instalado"]:
        return 2
    return 1 if any(v.status == "FALHA" and v.critica for v in verificacoes) else 0


if __name__ == "__main__":
    sys.exit(main())
