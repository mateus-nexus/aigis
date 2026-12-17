"""
Camada de persistencia do A.I.GIS.

Usa SQLite (biblioteca padrao do Python, sem dependencia externa) para
armazenar:

    - risk_history: cada avaliacao de risco calculada por regiao, ao longo
      do tempo. Esta tabela e a base de dados que, no futuro, pode
      alimentar um modelo de aprendizado de maquina treinado sobre o
      historico real coletado pelo proprio sistema (ver README, secao 11).
    - alerts: cada alerta efetivamente disparado, com o canal de despacho
      usado e o resultado do despacho.

O acesso e feito atraves da classe Database, que encapsula todas as
operacoes SQL e garante que o schema exista antes do primeiro uso.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Iterator, Optional

from aigis.aggregator import RegionRiskAssessment
from aigis.config import DEFAULT_DB_PATH


SCHEMA = """
CREATE TABLE IF NOT EXISTS risk_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region_id TEXT NOT NULL,
    region_nome TEXT NOT NULL,
    avaliado_em TEXT NOT NULL,
    escore_composto REAL NOT NULL,
    nivel_geral TEXT NOT NULL,
    detalhes_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_risk_history_region
    ON risk_history (region_id, avaliado_em);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    region_id TEXT NOT NULL,
    region_nome TEXT NOT NULL,
    tipo_ameaca TEXT NOT NULL,
    escore REAL NOT NULL,
    nivel TEXT NOT NULL,
    mensagem TEXT NOT NULL,
    criado_em TEXT NOT NULL,
    canais_despachados TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_alerts_region
    ON alerts (region_id, criado_em);
"""


class Database:
    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self.path = path
        self._inicializar_schema()

    @contextmanager
    def _conexao(self) -> Iterator[sqlite3.Connection]:
        conexao = sqlite3.connect(self.path)
        conexao.row_factory = sqlite3.Row
        try:
            yield conexao
            conexao.commit()
        finally:
            conexao.close()

    def _inicializar_schema(self) -> None:
        with self._conexao() as conexao:
            conexao.executescript(SCHEMA)

    def salvar_avaliacao(self, avaliacao: RegionRiskAssessment) -> None:
        with self._conexao() as conexao:
            conexao.execute(
                """
                INSERT INTO risk_history
                    (region_id, region_nome, avaliado_em, escore_composto, nivel_geral, detalhes_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    avaliacao.region_id,
                    avaliacao.region_nome,
                    avaliacao.avaliado_em.isoformat(),
                    avaliacao.escore_composto,
                    avaliacao.nivel_geral,
                    json.dumps(avaliacao.to_dict(), ensure_ascii=False),
                ),
            )

    def historico_regiao(self, region_id: str, limite: int = 50) -> list[dict]:
        """
        Retorna as ultimas avaliacoes salvas de uma regiao, mais recente
        primeiro, com `detalhes_json` decodificado de volta para um
        dicionario em `detalhes` (mesma convencao de ultimas_avaliacoes).
        Usado tanto pelo endpoint GET /risk-history/{id} quanto pelo painel
        web para comparativos de tendencia (ex.: media dos ultimos 7 dias
        no cartao de regiao, setas de tendencia por metrica).
        """
        with self._conexao() as conexao:
            linhas = conexao.execute(
                """
                SELECT * FROM risk_history
                WHERE region_id = ?
                ORDER BY avaliado_em DESC
                LIMIT ?
                """,
                (region_id, limite),
            ).fetchall()
            resultados = []
            for linha in linhas:
                registro = dict(linha)
                registro["detalhes"] = json.loads(registro.pop("detalhes_json"))
                resultados.append(registro)
            return resultados

    def registrar_alerta(
        self,
        region_id: str,
        region_nome: str,
        tipo_ameaca: str,
        escore: float,
        nivel: str,
        mensagem: str,
        criado_em: datetime,
        canais_despachados: list[str],
    ) -> int:
        with self._conexao() as conexao:
            cursor = conexao.execute(
                """
                INSERT INTO alerts
                    (region_id, region_nome, tipo_ameaca, escore, nivel, mensagem, criado_em, canais_despachados)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    region_id,
                    region_nome,
                    tipo_ameaca,
                    escore,
                    nivel,
                    mensagem,
                    criado_em.isoformat(),
                    json.dumps(canais_despachados, ensure_ascii=False),
                ),
            )
            return int(cursor.lastrowid)

    def alertas_ativos(self, janelas_horas: int = 72) -> list[dict]:
        """Retorna alertas criados dentro da ultima janela de horas informada."""
        with self._conexao() as conexao:
            linhas = conexao.execute(
                """
                SELECT * FROM alerts
                WHERE criado_em >= datetime('now', ?)
                ORDER BY criado_em DESC
                """,
                (f"-{janelas_horas} hours",),
            ).fetchall()
            return [dict(linha) for linha in linhas]

    def historico_alertas(self, region_id: Optional[str] = None, limite: int = 100) -> list[dict]:
        with self._conexao() as conexao:
            if region_id:
                linhas = conexao.execute(
                    """
                    SELECT * FROM alerts WHERE region_id = ?
                    ORDER BY criado_em DESC LIMIT ?
                    """,
                    (region_id, limite),
                ).fetchall()
            else:
                linhas = conexao.execute(
                    "SELECT * FROM alerts ORDER BY criado_em DESC LIMIT ?",
                    (limite,),
                ).fetchall()
            return [dict(linha) for linha in linhas]

    def ultimas_avaliacoes(self) -> list[dict]:
        """
        Retorna a avaliacao de risco mais recente de cada regiao que ja foi
        avaliada ao menos uma vez, com o campo `detalhes_json` decodificado
        de volta para um dicionario. Usado pelo painel web para exibir o
        estado atual sem precisar recalcular o risco a cada carregamento.
        """
        with self._conexao() as conexao:
            linhas = conexao.execute(
                """
                SELECT rh.* FROM risk_history rh
                INNER JOIN (
                    SELECT region_id, MAX(avaliado_em) AS max_avaliado_em
                    FROM risk_history
                    GROUP BY region_id
                ) ultimo
                ON rh.region_id = ultimo.region_id
                AND rh.avaliado_em = ultimo.max_avaliado_em
                """
            ).fetchall()
            resultados = []
            for linha in linhas:
                registro = dict(linha)
                registro["detalhes"] = json.loads(registro.pop("detalhes_json"))
                resultados.append(registro)
            return resultados
