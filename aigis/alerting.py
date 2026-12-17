"""
Gestor de alertas do A.I.GIS.

Avalia cada RegionRiskAssessment contra os limiares definidos em
aigis/config.py e, quando um ou mais escores individuais cruzam o limiar
de despacho, gera objetos Alert e os envia pelos canais habilitados:

    - Console (sempre ativo, usado tambem como trilha de auditoria).
    - Webhook (POST JSON para uma URL configurada via variavel de
      ambiente AIGIS_WEBHOOK_URL).
    - E-mail via SMTP (configurado via variaveis de ambiente).

Novos canais podem ser adicionados implementando a interface Notifier e
registrando a instancia em AlertManager.
"""

from __future__ import annotations

import json
import logging
import smtplib
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from email.mime.text import MIMEText
from typing import Optional

import requests

from aigis.aggregator import RegionRiskAssessment
from aigis.config import ALERT_DISPATCH_THRESHOLD, CRITICAL_DISPATCH_THRESHOLD, AlertingConfig

logger = logging.getLogger("aigis.alerting")

NOMES_AMEACA_LEGIVEL = {
    "enchente": "Enchente / Inundacao",
    "tempestade": "Tempestade Severa / Ciclone",
    "onda_de_calor": "Onda de Calor",
    "seca": "Seca",
    "incendio": "Incendio Florestal",
    "sismo_replica": "Replica Sismica",
}


@dataclass
class Alert:
    region_id: str
    region_nome: str
    tipo_ameaca: str
    escore: float
    nivel: str
    janela_horas: tuple[int, int]
    criado_em: datetime
    mensagem: str

    def to_dict(self) -> dict:
        return {
            "region_id": self.region_id,
            "region_nome": self.region_nome,
            "tipo_ameaca": self.tipo_ameaca,
            "escore": self.escore,
            "nivel": self.nivel,
            "janela_horas": list(self.janela_horas),
            "criado_em": self.criado_em.isoformat(),
            "mensagem": self.mensagem,
        }


class Notifier(ABC):
    """Interface para um canal de despacho de alertas."""

    nome: str = "base"

    @abstractmethod
    def enviar(self, alerta: Alert) -> bool:
        """Retorna True em caso de sucesso no envio, False caso contrario."""
        raise NotImplementedError


class ConsoleNotifier(Notifier):
    nome = "console"

    def enviar(self, alerta: Alert) -> bool:
        print(
            f"[A.I.GIS ALERTA] [{alerta.nivel}] {alerta.region_nome} "
            f"({alerta.region_id}) - {NOMES_AMEACA_LEGIVEL.get(alerta.tipo_ameaca, alerta.tipo_ameaca)} "
            f"- escore {alerta.escore}/100 - janela {alerta.janela_horas[0]}-{alerta.janela_horas[1]}h "
            f"- {alerta.mensagem}"
        )
        return True


class WebhookNotifier(Notifier):
    nome = "webhook"

    def __init__(self, url: str) -> None:
        self.url = url

    def enviar(self, alerta: Alert) -> bool:
        try:
            resposta = requests.post(self.url, json=alerta.to_dict(), timeout=10)
            resposta.raise_for_status()
            return True
        except requests.RequestException as exc:
            logger.warning("Falha ao despachar alerta via webhook: %s", exc)
            return False


class EmailNotifier(Notifier):
    nome = "email"

    def __init__(
        self,
        smtp_host: str,
        smtp_port: int,
        smtp_user: str,
        smtp_password: str,
        destinatario: str,
    ) -> None:
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port
        self.smtp_user = smtp_user
        self.smtp_password = smtp_password
        self.destinatario = destinatario

    def enviar(self, alerta: Alert) -> bool:
        assunto = (
            f"A.I.GIS - Alerta {alerta.nivel} - "
            f"{NOMES_AMEACA_LEGIVEL.get(alerta.tipo_ameaca, alerta.tipo_ameaca)} em {alerta.region_nome}"
        )
        corpo = (
            f"Regiao: {alerta.region_nome} ({alerta.region_id})\n"
            f"Ameaca: {NOMES_AMEACA_LEGIVEL.get(alerta.tipo_ameaca, alerta.tipo_ameaca)}\n"
            f"Nivel: {alerta.nivel}\n"
            f"Escore: {alerta.escore}/100\n"
            f"Janela estimada: {alerta.janela_horas[0]} a {alerta.janela_horas[1]} horas\n"
            f"Emitido em: {alerta.criado_em.isoformat()}\n\n"
            f"{alerta.mensagem}\n"
        )
        mensagem = MIMEText(corpo, _charset="utf-8")
        mensagem["Subject"] = assunto
        mensagem["From"] = self.smtp_user
        mensagem["To"] = self.destinatario

        try:
            with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=10) as servidor:
                servidor.starttls()
                servidor.login(self.smtp_user, self.smtp_password)
                servidor.send_message(mensagem)
            return True
        except (smtplib.SMTPException, OSError) as exc:
            logger.warning("Falha ao despachar alerta via e-mail: %s", exc)
            return False


class AlertManager:
    def __init__(self, config: Optional[AlertingConfig] = None) -> None:
        self.config = config or AlertingConfig()
        self.canais: list[Notifier] = [ConsoleNotifier()]
        if self.config.webhook_enabled:
            self.canais.append(WebhookNotifier(self.config.webhook_url))
        if self.config.email_enabled:
            self.canais.append(
                EmailNotifier(
                    smtp_host=self.config.smtp_host,
                    smtp_port=self.config.smtp_port,
                    smtp_user=self.config.smtp_user,
                    smtp_password=self.config.smtp_password,
                    destinatario=self.config.alert_email_to,
                )
            )

    def avaliar(self, avaliacao: RegionRiskAssessment) -> list[Alert]:
        """Gera um Alert para cada ameaca individual que cruzou o limiar de despacho."""
        alertas: list[Alert] = []
        for tipo, escore in avaliacao.escores.items():
            if escore.escore < ALERT_DISPATCH_THRESHOLD or not escore.confiavel:
                continue
            mensagem = self._montar_mensagem(avaliacao.region_nome, tipo, escore.escore, escore.detalhes)
            alertas.append(
                Alert(
                    region_id=avaliacao.region_id,
                    region_nome=avaliacao.region_nome,
                    tipo_ameaca=tipo,
                    escore=escore.escore,
                    nivel="CRITICO" if escore.escore >= CRITICAL_DISPATCH_THRESHOLD else "ALTO",
                    janela_horas=avaliacao.janela_horas,
                    criado_em=datetime.now(timezone.utc),
                    mensagem=mensagem,
                )
            )
        return alertas

    def despachar(self, alerta: Alert) -> list[str]:
        """Envia o alerta por todos os canais habilitados e retorna a lista dos que tiveram sucesso."""
        canais_com_sucesso: list[str] = []
        for canal in self.canais:
            # O canal de e-mail e reservado para alertas de nivel CRITICO,
            # para evitar saturar a caixa de entrada com alertas de nivel ALTO.
            if canal.nome == "email" and alerta.nivel != "CRITICO":
                continue
            if canal.enviar(alerta):
                canais_com_sucesso.append(canal.nome)
        return canais_com_sucesso

    @staticmethod
    def _montar_mensagem(region_nome: str, tipo_ameaca: str, escore: float, detalhes: str) -> str:
        nome_legivel = NOMES_AMEACA_LEGIVEL.get(tipo_ameaca, tipo_ameaca)
        return (
            f"Risco de {nome_legivel.lower()} elevado para {region_nome} nas proximas "
            f"24 a 72 horas (escore {escore}/100). Indicadores: {detalhes}"
        )
