# A.I.GIS - imagem de producao
# Executa a API REST (que tambem serve o painel web estatico em "/")
# com o agendador de monitoramento continuo embutido no mesmo processo.

FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PORT=8000

EXPOSE 8000

# --with-scheduler mantem o monitoramento continuo rodando junto com a API,
# no mesmo processo, o que e suficiente para a maioria dos provedores de
# hospedagem gratuitos ou de baixo custo (um unico servico web).
CMD ["sh", "-c", "python3 -m aigis.main serve --host 0.0.0.0 --port ${PORT} --with-scheduler --interval-minutes 30"]
