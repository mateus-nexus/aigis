# A.I.GIS
## Artificial Intelligence Global Impact Sentinel

Sistema de antecipação de catástrofes climáticas e geofísicas com janela de alerta de 24 a 72 horas.

---

## 1. Visão Geral

O A.I.GIS é um sistema de monitoramento contínuo que integra dados meteorológicos, dados de solo em tempo real, dados sísmicos e dados hidrológicos de fontes públicas, processa esses dados através de modelos de risco especializados por tipo de evento, e emite alertas classificados por severidade para regiões que apresentam probabilidade elevada de sofrer um desastre natural nas próximas 24 a 72 horas.

O sistema não depende de nenhuma chave de API paga. Todas as fontes de dados utilizadas são públicas e gratuitas, o que permite colocar o sistema em operação imediatamente, em qualquer ambiente com acesso à internet.

### 1.1 Escopo de cobertura

O sistema avalia, para cada região monitorada, seis tipos de ameaça:

1. Enchentes e inundações (Flood Risk)
2. Tempestades severas e ciclones (Storm Risk)
3. Ondas de calor (Heat Risk)
4. Seca (Drought Risk)
5. Incêndios florestais (Wildfire Risk)
6. Atividade sísmica e réplicas de terremotos (Seismic Risk)

Cada ameaça recebe uma pontuação de 0 a 100, uma classificação de severidade (BAIXO, MODERADO, ALTO, CRITICO) e uma janela temporal estimada de ocorrência dentro do intervalo de 24 a 72 horas.

### 1.2 Limitação declarada com honestidade

Nenhum sistema, público ou privado, é capaz de prever com certeza absoluta a ocorrência de um desastre natural. Terremotos, em particular, não têm precursores confiáveis o suficiente para previsão determinística no estado atual da ciência. O A.I.GIS não promete previsão certeira; ele promete uma avaliação de risco probabilística, fundamentada em indicadores meteorológicos, hidrológicos e sismológicos reconhecidos pela comunidade científica (índice de umidade do solo, índice de perigo de incêndio, queda de pressão atmosférica, decaimento de Omori para réplicas, entre outros), atualizada continuamente e combinada em um escore único por região.

Essa é a forma honesta de tornar a ideia original do documento "PROJETO NEXUS-ARK" operacionalmente viável: em vez de prometer previsão exata, o A.I.GIS entrega antecipação probabilística acionável, que é o que sistemas reais de alerta precoce (como o GDACS da ONU, o NOAA/NWS e o sistema de alerta de tsunami do Pacífico) efetivamente fazem hoje.

---

## 2. Arquitetura

```
                    +---------------------------+
                    |     FONTES DE DADOS       |
                    |---------------------------|
                    | Open-Meteo Forecast API   |  clima, vento, pressao, CAPE
                    | Open-Meteo Soil API       |  umidade do solo em tempo real
                    | Open-Meteo Flood API      |  vazao de rios
                    | USGS Earthquake Feed      |  sismos recentes
                    +-------------+-------------+
                                  |
                                  v
                    +---------------------------+
                    |   CAMADA DE INGESTAO      |
                    |   aigis/data_sources.py  |
                    |  normalizacao + cache +   |
                    |  tolerancia a falhas       |
                    +-------------+-------------+
                                  |
                                  v
                    +---------------------------+
                    |   MOTOR DE RISCO          |
                    |   aigis/risk_models.py   |
                    | flood / storm / heat /    |
                    | drought / wildfire /      |
                    | seismic                    |
                    +-------------+-------------+
                                  |
                                  v
                    +---------------------------+
                    |   AGREGADOR               |
                    |   aigis/aggregator.py    |
                    | escore composto por regiao |
                    | classificacao de severidade|
                    +-------------+-------------+
                                  |
                                  v
                    +---------------------------+
                    |   GESTOR DE ALERTAS       |
                    |   aigis/alerting.py      |
                    | avaliacao de limiares +   |
                    | despacho multi-canal       |
                    +-------------+-------------+
                                  |
                    +-------------+-------------+
                    |             |             |
                    v             v             v
              +---------+  +-----------+  +-----------+
              | Console |  | Webhook   |  | E-mail    |
              +---------+  +-----------+  +-----------+

                                  |
                                  v
                    +---------------------------+
                    |   PERSISTENCIA             |
                    |   aigis/database.py       |
                    |   SQLite: historico e       |
                    |   alertas emitidos          |
                    +-------------+-------------+
                                  |
                                  v
                    +---------------------------+
                    |   API REST / PAINEL       |
                    |   aigis/api.py            |
                    +---------------------------+
```

### 2.1 Ciclo de execução (`aigis/scheduler.py`)

O `Scheduler` executa um ciclo completo em intervalos configuráveis (padrão: 30 minutos):

1. Para cada região monitorada em `regions.yaml`, busca dados atualizados de todas as fontes.
2. Calcula o escore de risco de cada uma das seis ameaças.
3. Agrega os escores em uma avaliação única da região.
4. Persiste a avaliação no histórico.
5. Avalia se algum limiar de alerta foi cruzado.
6. Despacha os alertas pelos canais configurados.

---

## 3. Estrutura de arquivos

```
aigis_system/
  aigis/
    __init__.py         pacote principal
    config.py            configuracoes, limiares e carregamento de regioes
    data_sources.py      conectores as fontes de dados publicas
    risk_models.py       formulas de calculo de risco por tipo de ameaca
    aggregator.py        agregacao dos escores em avaliacao por regiao, cobertura de dados e protocolo tatico
    alerting.py          motor de alertas e canais de notificacao
    tactical.py           protocolo de resposta imediata (Early Action Protocol)
    route_resilience.py   grafo viario, relevo e Time-to-Isolation (secao 14.1; networkx obrigatorio, osmnx opcional)
    hyperlocal_alert.py   motor de regras do alerta hiperlocal (secao 14.2)
    resilience_service.py orquestra rotas + alerta, com cobertura de elevacao e cache (secao 14)
    offline_engine.py     bundle e estimativa de risco do modo desconectado (secao 14.3)
    diagnostico_osm.py    verificacao com dados reais do OpenStreetMap (secao 14.5)
    database.py          persistencia em SQLite
    api.py               API REST (FastAPI), WebSocket de tempo real e servidor do painel web
    realtime.py           barramento de eventos WebSocket (tempo real)
    geo_utils.py          utilitarios geograficos compartilhados (distancia, etc)
    scheduler.py          orquestrador do ciclo continuo de monitoramento
    main.py              ponto de entrada de linha de comando
    monitor.py           orquestra ingestao + risco + alertas + persistencia + linha do tempo preditiva
  static/
    index.html           painel web (mapa, camadas, timeline preditiva, protocolo tatico, alertas)
    offline-engine.js    motor de risco offline (mesma logica do Python, validada contra os mesmos vetores)
    offline-ui.js        armazenamento local, deteccao de queda, banner e alerta sonoro
    sw.js                service worker (painel carregavel sem rede)
    rotas-ui.js          bloco "Rotas de saida e alagamento" do painel lateral (secao 14.4)
  regions.yaml           lista de regioes monitoradas (editavel)
  requirements.txt       dependencias Python
  requirements-optional.txt  osmnx (malha viaria real), opcional
  Dockerfile              imagem pronta para publicar o sistema como site
  .dockerignore
  tests/
    test_risk_models.py  testes unitarios dos modelos de risco
    test_tactical.py      testes unitarios do protocolo de resposta imediata
    test_data_sources.py  testes unitarios da logica de janelas temporais (timeline)
  README.md              este documento
```

---

## 4. Instalação

Requer Python 3.10 ou superior.

```bash
cd aigis_system
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

---

## 5. Execução

### 5.1 Executar um ciclo único de avaliação (todas as regiões)

```bash
python3 -m aigis.main run-once
```

Imprime no console a avaliação de risco de cada região e qualquer alerta gerado.

### 5.2 Executar o monitoramento contínuo

```bash
python3 -m aigis.main monitor --interval-minutes 30
```

Executa o ciclo descrito na seção 2.1 indefinidamente, no intervalo definido.

### 5.3 Iniciar a API REST e o painel web

```bash
python3 -m aigis.main serve --host 0.0.0.0 --port 8000
```

Abrindo `http://localhost:8000` no navegador, o painel web (`static/index.html`) já é exibido automaticamente — a mesma API que serve os dados também serve a interface (ver seção 13).

Endpoints principais:

| Método    | Rota                        | Descrição                                         |
|-----------|-----------------------------|----------------------------------------------------|
| GET       | /health                     | Status do sistema, última execução e clientes de tempo real conectados |
| GET       | /config                      | Configuração pública do painel (ex.: se há chave de mapa CARTO habilitada) |
| GET       | /regions                    | Lista todas as regiões monitoradas                  |
| GET       | /geocode?consulta=          | Resolve um nome de local em coordenadas precisas (evita erro geográfico manual) |
| POST      | /regions                    | Adiciona uma nova região (geocodifica automaticamente se latitude/longitude forem omitidas) |
| GET       | /risk/{region_id}            | Avaliação de risco da região, calculada ao vivo e transmitida via WebSocket |
| GET       | /risk/current                | Última avaliação salva de cada região (leitura rápida, sem recalcular) |
| POST      | /monitor/run-once            | Dispara um ciclo completo de recálculo imediato sobre todas as regiões |
| GET       | /alerts/active               | Lista de alertas ativos no momento                  |
| GET       | /alerts/history?region_id=   | Histórico de alertas de uma região                  |
| GET       | /risk/{region_id}/trajectory  | Linha do tempo preditiva de uma região (agora, +12h, +24h, +48h, +72h) |
| GET       | /risk/trajectory              | Linha do tempo preditiva de todas as regiões (mais pesado; sob demanda) |
| GET       | /risk/{region_id}/hyperlocal  | Alerta hiperlocal e Time-to-Isolation (seção 14) |
| GET       | /risk/{region_id}/offline-bundle | Bundle compacto do modo desconectado (seção 14.3) |
| WS        | /ws                          | Canal de tempo real: envia cada avaliação e alerta assim que são calculados |

### 5.3.1 Funcionamento em tempo real

O painel web não depende apenas de requisições periódicas: ele abre uma conexão WebSocket em `/ws` assim que carrega. Toda vez que uma avaliação de risco é recalculada — seja pelo ciclo automático do `Scheduler`, seja por uma chamada manual a `/risk/{region_id}` ou `/monitor/run-once` feita por qualquer usuário — o resultado é transmitido imediatamente a todos os painéis abertos, sem que cada um precise perguntar "mudou alguma coisa?" em intervalos fixos.

Se a conexão em tempo real cair (rede instável, provedor reiniciando o serviço, etc.), o painel detecta a queda, exibe isso visualmente no indicador de status do cabeçalho, tenta reconectar automaticamente com backoff progressivo, e nesse meio tempo passa a se apoiar em uma sincronização periódica de segurança (a cada 10 minutos) para nunca ficar com dados parados indefinidamente.

O botão "Recalcular tudo agora" no cabeçalho do painel dispara `/monitor/run-once`, que busca dados atualizados de todas as fontes para todas as regiões imediatamente, fora do intervalo normal do agendador — útil para forçar uma atualização completa sob demanda.

### 5.4 Executar monitoramento e API simultaneamente

```bash
python3 -m aigis.main serve --with-scheduler --interval-minutes 30
```

---

## 6. Configuração de regiões (`regions.yaml`)

Cada região monitorada é definida por:

```yaml
- id: sao_paulo_br
  nome: "Sao Paulo, Brasil"
  latitude: -23.5505
  longitude: -46.6333
  pais: "BR"
  populacao_estimada: 12300000
```

Novas regiões podem ser adicionadas diretamente no arquivo, via `POST /regions` informando latitude/longitude manualmente, ou via `POST /regions` informando apenas `nome` — nesse caso, o sistema resolve a coordenada automaticamente através do endpoint `/geocode` (API de geocodificação da Open-Meteo), eliminando erros geográficos de digitação manual. Toda coordenada, informada manualmente ou resolvida por geocodificação, passa por uma validação de faixa (latitude entre -90 e 90, longitude entre -180 e 180) antes de ser aceita, e por uma checagem de proximidade: uma região a menos de 5km de outra já cadastrada é rejeitada, para evitar duplicidade (a mesma cidade monitorada duas vezes com nomes diferentes). Não há limite teórico de regiões monitoradas; o limite prático é a taxa de requisições permitida pelas APIs públicas utilizadas (ver seção 8).

---

## 7. Configuração de canais de alerta

Os canais de despacho são configurados em `aigis/config.py`, na classe `AlertingConfig`:

- **Console**: sempre ativo, usado como canal de auditoria e depuração.
- **Webhook**: envia um POST em JSON para uma URL configurável (integração com Slack, Discord, sistemas de defesa civil, etc.). Definir `AIGIS_WEBHOOK_URL` como variável de ambiente.
- **E-mail (SMTP)**: definir `AIGIS_SMTP_HOST`, `AIGIS_SMTP_PORT`, `AIGIS_SMTP_USER`, `AIGIS_SMTP_PASSWORD` e `AIGIS_ALERT_EMAIL_TO` como variáveis de ambiente.

Nenhuma credencial é armazenada em código; tudo é lido de variáveis de ambiente no momento da execução.

### 7.1 Configuração do provedor de mapa (opcional)

O painel web funciona imediatamente sem nenhuma configuração, usando camadas gratuitas e sem chave (Esri World Dark Gray Base como padrão, Esri World Imagery para satélite, NASA GIBS para luzes noturnas — ver seção 13.0). Se você também tiver uma chave de API da CARTO (para o estilo Voyager, oferecido como opção adicional no seletor de camadas), defina a variável de ambiente `AIGIS_CARTO_API_KEY` com o valor da sua chave real antes de iniciar o sistema:

```bash
export AIGIS_CARTO_API_KEY="sua_chave_real_aqui"
python3 -m aigis.main serve --with-scheduler
```

A chave nunca fica gravada em nenhum arquivo do projeto: o backend a lê da variável de ambiente e a entrega ao painel web em tempo de execução através do endpoint `GET /config`. Isso é seguro porque uma chave de mapa de provedor de tiles é feita para ser usada no navegador (como uma chave de mapa do Google Maps, por exemplo) — mas ainda assim ela fica fora do código-fonte versionado, e não em texto fixo no HTML.

Sem a variável definida (ou com o valor de exemplo `YOUR_KEY`, que o sistema reconhece e ignora), o painel continua funcionando normalmente no estilo gratuito, sem qualquer erro.

---

## 8. Fontes de dados utilizadas e seus limites reais

| Fonte                          | Dado fornecido                                              | Limite de uso                       |
|---------------------------------|---------------------------------------------------------------|--------------------------------------|
| Open-Meteo Forecast API         | temperatura, vento, rajadas, pressão, umidade, CAPE, precipitação horária até 16 dias, e observação "current" (nowcast mais recente, ~15 min) | uso livre não comercial, sem chave |
| Open-Meteo Geocoding API        | resolução de nome de local em latitude/longitude precisas    | uso livre não comercial, sem chave |
| Open-Meteo Soil Moisture        | umidade do solo em 4 camadas (0-1, 1-3, 3-9, 9-27 cm)          | incluído na mesma API de previsão   |
| Open-Meteo Flood API            | vazão diária de rios, histórico de 90 dias e previsão de 4 dias (modelo GloFAS) | uso livre não comercial, sem chave |
| USGS Earthquake Feed            | sismos globais em tempo real (GeoJSON)                        | público, sem chave, atualização a cada minuto |

Para uso comercial ou em produção crítica, a Open-Meteo recomenda registrar uma chave (gratuita ou paga conforme volume); o sistema já está estruturado para aceitar uma chave via variável de ambiente `AIGIS_OPENMETEO_API_KEY`, sem necessidade de alterar código.

---

## 9. Metodologia de cálculo de risco (resumo técnico)

Detalhada integralmente nos docstrings de `aigis/risk_models.py`. Resumo:

- **Enchente**: combina precipitação acumulada prevista para 72h, saturação do solo nas quatro camadas e o percentil real da vazão máxima prevista dentro da distribuição histórica de 90 dias do próprio ponto (percentual de dias recentes com vazão igual ou menor), em vez de uma aproximação por tendência — mais assertivo e diretamente comparável ao conceito hidrológico usual de "vazão acima do percentil X do período recente".
- **Tempestade/ciclone**: combina rajada de vento máxima prevista, taxa de queda da pressão atmosférica em 24h e energia potencial convectiva disponível (CAPE).
- **Onda de calor**: compara a temperatura máxima prevista com o percentil 90 histórico da própria série da região e a duração da sequência de dias acima do limiar.
- **Seca**: aproximação do Índice de Precipitação Padronizado (SPI) de curto prazo, com base no déficit de chuva acumulado em 30 dias frente à média histórica.
- **Incêndio florestal**: versão simplificada do Índice Canadense de Perigo de Incêndio (Fire Weather Index), combinando temperatura, umidade relativa, vento e déficit de chuva recente.
- **Sismo/réplica**: para sismos já ocorridos com magnitude relevante, estima a probabilidade de réplica significativa nas próximas 24-72h usando a Lei de Omori-Utsu, um modelo estatístico consolidado em sismologia. O sistema não afirma prever o sismo inicial; apenas as réplicas subsequentes a um evento já registrado.

Todos os limiares de classificação (BAIXO / MODERADO / ALTO / CRITICO) estão centralizados em `aigis/config.py`, na classe `RiskThresholds`, e podem ser recalibrados sem alterar a lógica de cálculo.

Os valores de "agora" (temperatura e umidade relativa atuais, usados nos cálculos de onda de calor e incêndio) usam o bloco `current` da Open-Meteo — a observação/nowcast mais recente disponível (tipicamente atualizada a cada 15 minutos) — em vez de aproximar pelo horário mais próximo da série de previsão, o que aumenta a precisão do estado "em tempo real" do sistema.

Cada avaliação também carrega um indicador de **cobertura de dados** (`cobertura_dados_pct`): a fração das seis ameaças que puderam ser calculadas com dados completos das fontes públicas no momento da consulta. Uma avaliação com cobertura parcial (por exemplo, se a API de vazão de rios estiver temporariamente fora do ar) continua sendo calculada e exibida, mas o painel sinaliza visualmente que parte dos dados estava indisponível, em vez de apresentar o escore composto com uma confiança que os dados não sustentam.

Cada ameaça individual também carrega um dicionário `metricas` (em `aigis/risk_models.py`) com os valores numéricos que compuseram o cálculo, já arredondados a uma casa decimal (ex.: `media_historica_30d_mm: 97.4`, nunca `97.39999999999999`). É esse dicionário estruturado — não mais um texto livre — que o painel web usa para desenhar os micro-cards com mini-barras de cada métrica secundária (rajada de vento, CAPE, saturação do solo, etc.), o texto de `detalhes` continua disponível como tooltip para depuração.

---

## 10. Linha do tempo preditiva (timeline)

Além da avaliação de "agora", o sistema calcula uma trajetória de risco em cinco horizontes fixos: **Agora, +12h, +24h, +48h e +72h**. A lógica (em `aigis/data_sources.fetch_weather_horizons` e `aigis/monitor.avaliar_trajetoria_regiao`) reaproveita o mesmo forecast meteorológico já disponível hoje (a Open-Meteo prevê até 16 dias à frente): para o horizonte "+48h", por exemplo, o sistema desloca a mesma janela de 72h usada no cálculo de "agora" para começar 48 horas no futuro, e roda exatamente as mesmas fórmulas de risco (`aigis/risk_models.py`) sobre essa janela deslocada — garantindo que "agora" e "+48h" sejam calculados de forma idêntica, apenas em pontos diferentes da série temporal.

Duas simplificações deliberadas, registradas aqui por transparência:

- O **percentil de vazão do rio** (usado no risco de enchente) é calculado uma única vez para "agora" e reaproveitado em todos os horizontes: a distribuição histórica de 90 dias não muda de forma relevante dentro de uma janela de 72h, e a API de vazão tem resolução diária, não horária.
- A **probabilidade de réplica sísmica**, ao contrário, é recalculada corretamente para cada horizonte: a Lei de Omori-Utsu depende do tempo decorrido desde o evento principal, e o cálculo usa `horas_desde_evento + h` a cada passo.

No painel web, o controle "Linha de Decisão Ramificada" (abaixo do mapa) busca a trajetória de todas as regiões em uma única chamada (`GET /risk/trajectory`) na primeira vez que o usuário clica em um horizonte (ou em "Atualizar previsão temporal") — não é buscada no carregamento da página, pois envolve uma consulta às fontes de dados públicas por região. Depois de carregada, alternar entre Agora/+12h/+24h/+48h/+72h é uma operação puramente local (sem nova chamada de rede): as cores, o raio e o anel de urgência de cada marcador, o mapa de calor e o painel de detalhe (incluindo o Protocolo de Resposta Imediata, seção 11) são recalculados instantaneamente a partir dos dados já carregados.

---

## 11. Protocolo de Resposta Imediata (Early Action Protocol)

Cada avaliação de risco inclui um bloco `protocolo_resposta`, gerado por `aigis/tactical.py`, que traduz o resultado numérico em uma recomendação de leitura rápida:

- **Nível de Alerta Operacional**: VERDE / AMARELO / LARANJA / VERMELHO — mapeamento direto da classificação BAIXO/MODERADO/ALTO/CRITICO já calculada por `RiskThresholds` (não é uma segunda escala paralela a recalibrar).
- **Vetor de ameaça principal**: a ameaça de maior escore entre as calculadas com dados confiáveis, e a janela crítica de impacto (24-72h, ou a janela do horizonte selecionado na timeline).
- **2 a 3 ações recomendadas**: escolhidas por uma tabela em `aigis/tactical.py`, indexada pelo tipo de ameaça dominante e por dois níveis de urgência (`urgente` para ALTO/CRITICO, `preparatorio` para MODERADO) — por exemplo, prontidão de equipes de drenagem e alerta a áreas ribeirinhas para enchente em nível urgente, ou corte preventivo de linhas expostas e suspensão de atividades ao ar livre para tempestade severa.

O módulo é deliberadamente separado do motor de risco (`aigis/aggregator.py`): o cálculo do escore é matemática de risco; a tabela de ações é política operacional, que tende a mudar por razões institucionais diferentes — separar os dois permite recalibrar a tabela de ações (por exemplo, para se adequar ao protocolo de uma defesa civil específica) sem tocar na lógica de risco.

---

## 12. Testes

```bash
python3 -m pytest tests/ -v
```

126 testes, todos com dados sintéticos e sem acesso à internet:

| Arquivo | Testes | O que cobre |
|---------|-------:|-------------|
| `test_risk_models.py` | 13 | fórmulas de cálculo de risco |
| `test_aggregator.py` | 3 | escore composto, piso de segurança com dados parciais |
| `test_tactical.py` | 5 | protocolo de resposta imediata |
| `test_data_sources.py` | 5 | janelas temporais da linha do tempo preditiva |
| `test_api_routes.py` | 6 | ordem das rotas (impede que `/risk/{id}` sombreie rotas literais) |
| `test_route_resilience.py` | 9 | grafo, declividade, aspecto da vertente, Time-to-Isolation |
| `test_alagamento.py` | 19 | HAND, fundo de vale, ativação por horizonte, causa do corte, malha desconexa, geometria e busca de água; **regressão da via plana em baixada** |
| `test_malha_real.py` | 9 | modo "exigir malha real" (sem fallback silencioso), raio configurável, teto de nós, chave do cache |
| `test_diagnostico_osm.py` | 8 | lógica do diagnóstico com dados reais (PASS/AVISO/FALHA) e fluxo completo com OSM simulado |
| `test_rotas_ui_js.py` | 1 | bloco do painel: estados visuais, escape de HTML vindo do OSM, nunca "rota livre", gerenciador de requisições |
| `test_hyperlocal_alert.py` | 22 | regras do alerta, supressão anti-fadiga, "nunca inventar dado" |
| `test_resilience_service.py` | 10 | cobertura de elevação, cache, cenário ponta a ponta |
| `test_offline_engine.py` | 6 | motor offline em Python contra vetores calculados à mão |
| `test_offline_engine_js.py` | 1 | o mesmo motor em JavaScript, contra os mesmos vetores |
| `test_offline_ui_js.py` | 1 | decisão de som, formatação, armazenamento, histerese de conexão |
| `test_offline_ui_layout_js.py` | 1 | layout da interface offline (DOM simulado): botão montado no cabeçalho em fluxo normal, fallback nunca no topo, menu abre/fecha, painel abaixo do cabeçalho |
| `test_service_worker_js.py` | 1 | service worker online/offline (`/health` jamais vem do cache) |
| `test_api_resiliencia.py` | 6 | endpoints `hyperlocal` e `offline-bundle` |

Os testes `*_js.py` executam código JavaScript via **Node.js**; sem Node no `PATH` eles avisam explicitamente que não validaram nada, em vez de passar em silêncio. Os testes de endpoint exigem `fastapi`. O **OSMnx real nunca é exercitado pela suíte** (exige rede e a dependência pesada): o grafo que ele devolve é um `MultiDiGraph` do NetworkX comum, e é esse tipo de grafo, com nome de via e relevo definidos, que os testes de ponta a ponta usam. A chamada `ox.graph_from_point` e a consulta de corpos hídricos precisam, portanto, ser verificadas por quem rodar o sistema com rede (ver "Primeira execução com OSMnx", na seção 14).

---

## 13. Painel web e publicação como site

O A.I.GIS já inclui um painel web (`static/index.html`) servido pela própria API REST — não é necessário nenhum servidor separado de frontend. Ao rodar `python3 -m aigis.main serve`, o painel fica disponível na raiz (`/`) e consome os mesmos endpoints descritos na seção 5.3, incluindo `GET /risk/current`, que devolve a última avaliação já calculada de cada região sem precisar recomputar nada — o que torna o carregamento do painel praticamente instantâneo depois do primeiro ciclo do agendador.

O painel mostra um mapa global com todas as regiões monitoradas, coloridas pelo nível de severidade (BAIXO, MODERADO, ALTO, CRITICO), com o raio do marcador proporcional ao escore e um anel pulsante ao redor de regiões em estado CRÍTICO. Uma lista lateral de regiões, um painel de detalhe com o Protocolo de Resposta Imediata e o escore de cada uma das seis ameaças em micro-cards, e uma faixa inferior com os alertas ativos completam a interface. Ele se atualiza em tempo real via WebSocket (ver seção 5.3.1), com sincronização periódica como rede de segurança.

### 13.0.1 Cartões de região, holograma comparativo e linha de decisão ramificada

Três recursos de interface, todos alimentados por dados reais já calculados pelo backend — nenhum número decorativo ou fixo:

- **Cartões de região**: cada região na lista lateral mostra o ícone (vetorial, sem emoji) da sua ameaça dominante e o escore como uma barra de gauge horizontal colorida pela severidade. Passar o mouse sobre um cartão projeta um painel flutuante conectado por uma linha pontilhada, com o ícone ampliado e um comparativo: escore agora vs. média dos últimos 7 dias, calculado a partir de `GET /risk-history/{region_id}` (cacheado no navegador por região). Se a região ainda não tem uma semana de histórico, o painel informa isso claramente em vez de inventar um número.
- **Linha de Decisão Ramificada** (antiga "linha do tempo preditiva"): sob cada horizonte (+12h, +24h, +48h, +72h), um pequeno marcador tático mostra a ação operacional genérica correspondente ao nível operacional **já calculado pelo backend** para aquele horizonte específico (`aigis/tactical.py`, via a trajetória carregada em `/risk/trajectory`) — VERMELHO vira "Gatilho de Evacuação", LARANJA vira "Envio de Suprimentos", AMARELO vira "Monitoramento Reforçado", VERDE vira "Rotina". Passar o mouse sobre um marcador abre um popup com as métricas reais que sustentam a ameaça dominante *naquele horizonte* e traça uma linha pontilhada até o cartão de métrica correspondente no painel de detalhe, se estiver visível. Clicar em qualquer horizonte (não apenas em "Agora") carrega a previsão automaticamente na primeira vez, sem exigir um passo manual separado — e o cabeçalho do painel de detalhe sempre mostra um selo "JANELA ATIVA" explícito (AGORA ou PROJEÇÃO +Nh), com uma transição rápida de opacidade a cada troca, para que fique claro que os dados exibidos correspondem ao horizonte selecionado. Se a projeção daquele horizonte especificamente não estiver disponível para a região (por exemplo, uma falha pontual da fonte de dados), o painel diz isso explicitamente em vez de reexibir os dados de "agora" sem avisar.
- **Próximo Gatilho Crítico**: dentro do card do Protocolo de Resposta Imediata, uma linha indica em qual horizonte (se houver) o sistema projeta a situação escalar para LARANJA ou VERMELHO, varrendo a trajetória já carregada — sem trajetória carregada, o painel diz isso explicitamente em vez de omitir a informação.
- **Tendência por métrica**: cada micro-card de métrica secundária (precipitação, CAPE, rajada de vento, etc.) compara a leitura mais recente com a anterior (via `GET /risk-history/{region_id}`) e mostra uma seta de tendência com uma borda pulsante colorida pela magnitude da variação — não pela direção "boa ou ruim" (que varia por métrica e por contexto), apenas pela intensidade da mudança.
- **Gerar Protocolo Imediato para Equipes de Campo**: abre uma versão limpa e imprimível do protocolo tático da região selecionada (nova aba, já pronta para impressão), com o nível operacional, a ameaça principal, a janela crítica e as ações recomendadas — pensada para ser levada a campo, sem o restante da interface do painel.

> Nota de escopo: o mockup de referência usado para desenhar esses recursos mostrava ilustrações isométricas 3D de baixo polígono por região. Reproduzir arte 3D real está fora do alcance razoável de um dashboard em HTML/SVG desenhado à mão — o painel usa, em vez disso, ícones vetoriais 2D limpos e consistentes com o restante da identidade visual (mesma paleta, mesmo traço), sem nenhum emoji.

### 13.0.2 Paleta tática e vidro translúcido (glassmorphism)

A hierarquia de severidade usa tons neon/táticos (`--baixo:#00f59b`, `--moderado:#ffb703`, `--critico:#ff3366`, mais `--alto:#ff7a1a` como laranja intermediário), sincronizados entre `static/index.html` e `aigis/tactical.py` — o backend e o painel usam exatamente a mesma paleta, não duas fontes de verdade divergentes. Cartões de região, o painel holográfico, o popup tático e o card de escore composto usam fundo translúcido (`rgba(11,15,25,0.85)`) com `backdrop-filter: blur(8px)` e uma borda ciano sutil (`#00e5ff` em baixa opacidade). Tags de emergência (nível CRITICO/VERMELHO) têm um pulso suave — sinal funcional de urgência, não decorativo, na mesma linguagem visual do anel pulsante dos marcadores do mapa.

### 13.0 Camadas de mapa

O seletor de camadas (canto superior direito do mapa) oferece:

- **Escuro (padrão)**: Esri World Dark Gray Base — canvas escuro gratuito e estável, sem exigir chave de API (substituiu o nível gratuito antigo da CARTO, que passou a exibir a marca d'água "API KEY REQUIRED").
- **Satélite**: Esri World Imagery.
- **Luzes noturnas (NASA)**: imagem real de luzes noturnas (NASA GIBS VIIRS City Lights 2012), útil para correlacionar densidade de infraestrutura com o impacto potencial de um evento; resolução nativa até zoom 8.
- **CARTO Voyager**: aparece como opção adicional somente se uma chave for configurada em `AIGIS_CARTO_API_KEY` (seção 7.1) — não substitui as demais, o usuário escolhe.
- **Mapa de calor de risco** (overlay, opcional): concentração visual do escore composto de cada região, construída a partir dos próprios dados calculados pelo sistema — não é imagem de satélite de focos de incêndio.

Se a camada ativa falhar ao carregar um tile, o painel troca automaticamente para OpenStreetMap padrão como último recurso, para o mapa nunca ficar em branco.

> Observação para hospedagem: os provedores citados abaixo (Render, Railway e um VPS com Docker) suportam WebSocket nativamente, então o canal `/ws` funciona sem configuração adicional. Caso utilize outro provedor, confirme que ele repassa conexões WebSocket (e não apenas HTTP tradicional) antes de publicar.

### 13.1 Colocar o site no ar (passo a passo)

O projeto já inclui um `Dockerfile` pronto, então o caminho mais simples é usar um provedor que aceite deploy via Docker. Três opções gratuitas ou de baixo custo:

**Opção A — Render.com (mais simples)**
1. Crie uma conta em render.com e um novo repositório Git com o conteúdo desta pasta (github.com é a forma mais direta).
2. No Render, clique em "New" → "Web Service", conecte o repositório.
3. Environment: Docker (o Render detecta o `Dockerfile` automaticamente).
4. Plano gratuito ou pago, conforme a necessidade de disponibilidade contínua.
5. Não é necessário configurar nenhuma variável de ambiente para o funcionamento básico. Ao concluir o deploy, o Render fornece uma URL pública (algo como `https://aigis.onrender.com`) — esse é o site final, pronto para qualquer pessoa acessar.

**Opção B — Railway.app**
1. Crie um novo projeto a partir do repositório Git.
2. O Railway também detecta o `Dockerfile` automaticamente e expõe uma URL pública.
3. Defina a variável `PORT` apenas se o provedor exigir explicitamente (o `Dockerfile` já lê `PORT` do ambiente).

**Opção C — Servidor próprio (VPS) com Docker**
```bash
git clone <endereco-do-seu-repositorio>
cd aigis_system
docker build -t aigis .
docker run -d -p 80:8000 --restart unless-stopped --name aigis aigis
```
Depois disso, aponte um domínio (via registro DNS tipo A) para o IP do servidor, e o site estará acessível por esse domínio na porta 80. Para HTTPS, coloque um proxy reverso como Caddy ou Nginx com Let's Encrypt na frente do container.

### 13.2 Persistência de dados em produção

Por padrão, o histórico de risco e os alertas ficam salvos em `aigis_data.sqlite3`, um arquivo local. A maioria dos provedores de hospedagem em contêiner tem sistema de arquivos efêmero, ou seja, o arquivo pode ser apagado a cada novo deploy. Isso não impede o sistema de funcionar — ele recalcula tudo normalmente — mas apaga o histórico acumulado. Para preservar o histórico entre deploys:

- Na Render e no Railway, associe um "volume" persistente ao serviço e ajuste `DEFAULT_DB_PATH` em `aigis/config.py` para um caminho dentro desse volume.
- Em um VPS próprio com Docker, monte um volume local: adicione `-v $(pwd)/dados:/app/dados` ao comando `docker run` e ajuste `DEFAULT_DB_PATH` para apontar para `/app/dados/aigis_data.sqlite3`.

### 13.3 Domínio e nome do site

Qualquer um dos provedores acima já fornece uma URL pública gratuita no formato `nome-do-servico.provedor.com`, suficiente para compartilhar o acesso com qualquer pessoa. Um domínio próprio pode ser registrado em qualquer serviço de domínios e apontado para a URL do provedor através de um registro CNAME.

---

## 14. Módulos de resiliência crítica

Três módulos tratam do que acontece **depois** do escore de risco: se as vias de fuga continuam utilizáveis, como dizer isso a uma pessoa em uma frase útil, e como continuar funcionando quando a rede cai. Os dois primeiros dependem de `networkx` (leve, já no `requirements.txt`); a malha viária real do OpenStreetMap exige `osmnx`, que é **opcional** (`requirements-optional.txt`). Nenhum deles é carregado pelo ciclo de monitoramento: se faltar uma dependência, a função afetada devolve um `aviso` explicando o que não foi calculado, e o restante do sistema segue normalmente.

### 14.1 Risco preditivo de isolamento de rotas (`aigis/route_resilience.py`)

A malha viária ao redor da região vira um grafo (NetworkX). Cada nó recebe elevação real da API de elevação da Open-Meteo (gratuita, sem chave); cada aresta recebe **declividade** e **aspecto da vertente** (a direção para onde o terreno *desce*, que é o que "encosta voltada para o Sul" significa — e não o rumo da via). Para cada horizonte da linha do tempo preditiva (0, 12, 24, 48, 72 h), as arestas em risco **naquele horizonte** são removidas, e o **Time-to-Isolation** é o primeiro horizonte em que o ponto de origem não alcança nenhuma zona segura no grafo restante. Uma aresta pode estar em risco por três motivos, cada um com a sua condição de ativação: **deslizamento** (declividade alta + escore de enchente crítico: a chuva satura a encosta), **tempestade** (declividade alta + escore de tempestade crítico: árvores e postes sobre a via) e **alagamento** (via suscetível a alagar + escore de enchente alto; ver abaixo). Vento não alaga rua: tempestade crítica sozinha não ativa o alagamento. O resultado informa também **por quê**: `motivos_isolamento` lista só as causas individualmente suficientes (se o alagamento sozinho já isola o ponto, a lista é `["alagamento"]`).

- **Malha real × sintética.** Com `osmnx` e rede, a malha vem do OpenStreetMap (nomes de rua reais). Sem eles, o módulo cai automaticamente para uma grade sintética, útil para desenvolvimento e teste. **Com a grade sintética, o sistema não emite nenhuma conclusão sobre rotas** — nem nome de via, nem horizonte de corte, nem "nenhum corte identificado": uma grade fictícia não é um dado do mundo, e quem lê só um SMS agiria sobre a conclusão sem ver a ressalva.
- **Zona segura padrão.** Sem abrigos informados, a zona segura é a borda da malha analisada (aproximação de "sair do bairro"). Para uso operacional, informe os abrigos reais da Defesa Civil local.
- **Cobertura de elevação.** Se a API de elevação falhar para mais da metade da malha, a análise de rotas **não é executada** e a resposta diz isso. Sem declividade, nenhuma aresta seria marcada em risco, e o resultado "a rota nunca isola" seria uma garantia falsa nascida de um dado ausente. Uma falha de elevação também não é guardada no cache (a malha com relevo válido é reutilizada por 24 h).

- **Alagamento: cota baixa, fundo de vale e proximidade de corpos hídricos.** A regra por declividade só enxerga *escorregamento*. Rua que alaga é, em geral, rua **plana**, em baixada, junto a um rio — exatamente o tipo de via que a declividade nunca marca. Sem esta análise, o sistema podia concluir "a rota não é cortada" para uma rua que ia alagar: uma falsa segurança. Dois indicadores independentes marcam uma via como suscetível: (1) **HAND**, a altura do ponto acima do corpo hídrico mais próximo (cota do nó menos a cota da água), considerada só dentro de 250 m da água e abaixo de 5 m — a proximidade sozinha não basta: uma rua a 100 m do rio mas 25 m acima dele não alaga; (2) **fundo de vale**, nó 5 m ou mais abaixo da média da vizinhança de 300 m, que usa só as cotas da própria malha e portanto cobre o córrego que não está mapeado. Os corpos hídricos vêm do OpenStreetMap via `osmnx`; cada ponto amostrado ao longo do rio recebe a sua cota da API de elevação.
- **"Não sei" nunca vira "não há água".** `buscar_pontos_agua` devolve `None` quando não foi possível consultar (sem `osmnx`, sem rede, erro) e `[]` quando a consulta funcionou e não há água mapeada no raio. Os dois casos não podem ser confundidos, e o motor de alerta **nunca** afirma que a rota está livre: o máximo que diz é "nenhum corte identificado nas próximas 72h (estimativa; não é garantia)", seguido do que foi e do que não foi avaliado — alagamento avaliado por completo, só parcialmente, ou **não avaliado** (nesse caso o texto diz que a rota "pode estar sujeita a alagamento não detectado por esta análise", e o SMS traz a ressalva também, porque quem lê só o SMS não vê o resto). O `aviso` da API repete o mesmo diagnóstico.
- **Malha desconexa não é achado de risco.** Se o ponto não alcança a zona segura *nem sem risco nenhum* (recorte da malha pelo raio da consulta, ruas de mão única), isso é um defeito da malha: o resultado vem com `malha_desconexa = true` e **sem** horizonte de isolamento. Não se manda ninguém evacuar por causa de um artefato.

**Limitação do alagamento — leia antes de usar.** A cota vem de um modelo digital de elevação de cerca de 90 m, com erro vertical da ordem de 4 m: do mesmo tamanho dos limiares de 5 m. Isto é uma **triagem de vias candidatas a alagar**, não uma cota de inundação medida, e **erra nos dois sentidos** (marca via que não alaga; deixa de marcar via que alaga). Não substitui mapa de risco de inundação nem a observação local, e a ausência de vias marcadas **nunca** deve ser lida como garantia. Cada resultado carrega `analise_alagamento.confianca` com essa ressalva. Os pontos de água são amostrados a cada 40 m, com teto de 300 pontos (limite de chamadas de elevação): em áreas com muita água a amostragem fica mais espaçada.

**Limitação metodológica geral — leia antes de usar.** A classificação de arestas em risco (deslizamento, tempestade e alagamento) é um **proxy de engenharia**: limiares configuráveis combinados com o risco de enchente/tempestade já calculado, **não** um laudo geotécnico ou hidrológico. Não substitui uma carta de susceptibilidade a deslizamento nem um mapa de inundação de órgão competente (CPRM, Instituto Geológico, Defesa Civil municipal). Os limiares padrão (`LimiaresIsolamento`: 25% de declive; escores 50/60 para deslizamento/tempestade e 50 para alagamento; HAND de 5 m e raio de 250 m da água; fundo de vale de 5 m em 300 m) são pontos de partida razoáveis, não constantes científicas: calibre-os com dados locais antes de qualquer uso operacional.

### 14.2 Alerta hiperlocal (`aigis/hyperlocal_alert.py`)

Motor de regras **determinístico** (sem modelo de linguagem): o mesmo conjunto de entradas sempre produz a mesma mensagem, e cada frase é rastreável até a regra e o dado que a gerou. Duas saídas a partir dos mesmos fatos: `mensagem_sms` (compacta) e `mensagem_detalhada`. Exemplo de saída:

> `[A.I.GIS] SAO JOSE DO RIO PRETO - ALERTA VERMELHO. Encosta de 38° ao Sul. Chuva prevista 180 mm/72h. Rota pela Rua da Encosta deve ser cortada em ate +24h.`
>
> (155 caracteres: cabe em um único segmento de SMS. Saída real do motor para um cenário de teste com encosta de 78% de declive voltada para o Sul e rota pela via de encosta; a rua do exemplo é do cenário, não de um mapa real.)

Princípios: (1) **nunca inventar dado** — sem elevação não há frase de encosta; sem consulta de corpos hídricos não há frase de rio; "não sei" nunca vira "não há água por perto"; (2) **combater a fadiga de alerta** — sem motivo real (risco BAIXO em todos os horizontes e nenhum isolamento previsto) a função retorna `None`: silêncio é uma resposta válida, e alertas que disparam sempre ensinam a ignorar todos; (3) o texto não cita infraestrutura que o sistema não conhece (por exemplo, dutos laterais); (4) **nunca afirma que a rota está livre** — a frase "a rota permanece viável" foi removida de propósito, porque saía mesmo quando o alagamento nem tinha sido avaliado; o texto diz que a análise não identificou corte e o que foi e o que não foi avaliado; (5) informa a **causa** do corte (alagamento, risco de deslizamento, queda de árvores e postes), porque quem precisa decidir para onde ir depende dela.

### 14.3 Modo desconectado (`aigis/offline_engine.py`, `static/offline-engine.js`, `static/offline-ui.js`, `static/sw.js`)

Enquanto há rede, o servidor monta por região um **bundle** de poucos KB (`GET /risk/{id}/offline-bundle`): os checkpoints de risco já calculados pelos modelos completos, a curva horária das próximas 12 h (chuva em mm/h, rajada, temperatura), o horizonte de isolamento e o alerta hiperlocal. O navegador o guarda em `localStorage` (JSON compacto, adequado ao tamanho; Pickle/DuckDB não se aplicam a um navegador). Sem conexão, o painel recalcula o risco **a cada 15 s usando só o relógio do dispositivo**, mostra um banner `MODO OFFLINE` com a idade dos dados, a contagem regressiva até o corte da rota e o alerta hiperlocal, e emite alerta sonoro e visual.

- **Por que interpolar em vez de portar as fórmulas.** O dispositivo interpola linearmente entre os checkpoints do servidor, em vez de reimplementar as seis fórmulas de risco em JavaScript — o que criaria uma segunda cópia da matemática, que divergiria da original, e não teria como medir percentil de vazão ou umidade do solo. O custo é a fidelidade: toda saída traz `fidelidade: "reduzida"`, e passado o último checkpoint o motor **não extrapola** — mantém o último valor e marca `expirado`, com aviso visível de que aquilo não é uma previsão.
- **Pisos de segurança.** Uma rajada curta de chuva intensa entre dois checkpoints seria escondida pela interpolação; por isso a intensidade da hora corrente impõe um piso ao nível (chuva forte ⇒ ao menos MODERADO; muito forte ⇒ ao menos ALTO; idem rajadas). O piso só sobe o nível, nunca baixa.
- **Detecção de queda de conexão.** `navigator.onLine` sozinho não basta: continua `true` em uma rede local sem internet, que é exatamente o cenário de torre ou fibra caída. Há também um heartbeat em `/health` — que o service worker **nunca** serve do cache, senão o modo offline jamais ativaria — com histerese (duas falhas seguidas; ou uma, se o navegador já informa que está offline), para que um `/health` lento não gere alarme falso.
- **Duas implementações, um conjunto de vetores.** O motor existe em Python e em JavaScript. Ambos são validados contra os mesmos vetores (`tests/fixtures/offline_vectors.json`), cujos valores esperados foram **calculados à mão** — cada implementação é conferida contra a matemática, e não contra a outra.

**Limitações conhecidas do modo desconectado:**
- Navegadores só liberam áudio após um gesto do usuário: clique em **"Ativar alertas sonoros" enquanto ainda há conexão**.
- **Layout.** Os controles do modo offline são **um único botão compacto, "Modo offline", dentro do cabeçalho**, com um menu que abre sob demanda (status da conexão, "Ativar alertas sonoros", "Preparar offline"); nada flutua sobre o cabeçalho. Quando a rede cai, o botão passa a "MODO OFFLINE" em âmbar e o painel de risco offline aparece **abaixo** do cabeçalho, posicionado pela altura real dele. Sem o slot `#aigis-offline-slot` na página, o botão cai no canto inferior direito. (Uma versão anterior ancorava o botão com `position: fixed` no centro do topo e cobria o título e os contadores; os testes de layout agora impedem a regressão.)
- Os tiles do mapa **não** são guardados offline (o mapa aparece sem fundo); o painel de risco offline não depende dele.
- O service worker exige HTTPS ou `localhost`.
- "Preparar offline (todas)" baixa um bundle por região, e cada um aciona consultas às fontes públicas: faça-o **antes** de uma tempestade, não durante.
- O dispositivo precisa ter aberto o painel com rede ao menos uma vez para o service worker e o bundle estarem no cache.
- O relógio do dispositivo é a única referência de tempo; um relógio atrasado é sinalizado (`relogio_inconsistente`), mas não corrigido.

**Endpoints novos:**

| Método | Rota | Descrição |
|--------|------|-----------|
| GET | `/risk/{region_id}/hyperlocal` | Terreno imediato, Time-to-Isolation (com causa do corte) e alerta hiperlocal; `aviso` e `alagamento` informam o que foi e o que não foi avaliado |
| GET | `/risk/{region_id}/offline-bundle?horas=12&incluir_rotas=true` | Bundle compacto para o modo desconectado (`horas` limitado a 1–72) |

**Instalação.** `pip install -r requirements.txt` já inclui `networkx`. Para a malha viária real: `pip install -r requirements-optional.txt` (OSMnx puxa GeoPandas/Shapely, que dependem de GDAL/GEOS; em hospedagem gratuita ou `python:slim` isso pode exigir pacotes de sistema adicionais ou falhar — por isso é opcional e o `Dockerfile` não o instala).

### 14.4 Bloco "Rotas de saída e alagamento" no painel

No painel lateral, abaixo do Protocolo de Resposta Imediata, há um bloco que mostra: o **tempo até o isolamento** da rota de saída (com a causa: alagamento, risco de deslizamento ou queda de árvores e postes), uma linha do tempo de chips por horizonte (vermelho = corte previsto; cinza = nenhum corte identificado, "não é garantia"), a situação do **alagamento** (avaliado por completo, parcialmente ou **NÃO avaliado**, com o nº de pontos de água e de nós suscetíveis e a ressalva de confiança do relevo), se o próprio ponto está em zona suscetível, os **avisos** da análise e o **alerta hiperlocal** em texto e em versão SMS (com a contagem de caracteres).

A análise é **sob demanda** (botão "Analisar rotas de saída"): ela monta a malha viária e consulta elevação e corpos hídricos, e a primeira de uma região pode levar de vários segundos a alguns minutos; disparar isso a cada seleção de região sobrecarregaria as APIs públicas. O resultado fica guardado por região, não há requisições duplicadas, e há um botão "Reanalisar". Análises com mais de 30 minutos são sinalizadas como defasadas. O bloco é independente do horizonte escolhido na linha do tempo (a análise já cobre 0 a 72 h).

Três garantias de projeto: (1) **nunca afirma que a rota está livre** (cada combinação de dados é testada contra as frases "permanece viável", "rota livre" e "sem risco"); (2) com malha simulada ou malha desconexa, **não mostra corte nem horizonte**: mostra "indisponível" ou "inconclusivo"; (3) **todo texto vindo do OpenStreetMap é escapado** antes de entrar no HTML, porque nomes de rua são editáveis por qualquer pessoa. O código está em `static/rotas-ui.js` (separado do `index.html` para ser testável); se esse arquivo não carregar, o painel funciona normalmente, só sem o bloco. **Limitação:** a ligação no `index.html` (instanciar o gerenciador, inserir o bloco, capturar o clique) foi validada por sintaxe e por testes das peças, mas não foi exercitada em um navegador real.

### 14.5 Testar com dados reais do OpenStreetMap (São Paulo, Caraguatatuba)

**Por que um modo próprio.** Em produção, se o OSMnx falha, o módulo cai *em silêncio* para uma grade sintética. É o comportamento certo para a API não cair, mas é o pior possível para **testar**: você acreditaria ter validado o OpenStreetMap quando validou a grade. Por isso existe o modo que **falha alto**.

**1. Instale o OSMnx** (opcional, fora do `requirements.txt`; precisa de internet):

```bash
pip install -r requirements-optional.txt
```

**2. Rode o diagnóstico**, que usa a malha real sem nenhum fallback e imprime PASS/AVISO/FALHA com a causa provável e a correção:

```bash
python -m aigis.diagnostico_osm caraguatatuba_br
python -m aigis.diagnostico_osm sao_paulo_br --raio-km 1.0
python -m aigis.diagnostico_osm --lat -23.62 --lon -45.41 --nome "Meu ponto"
```

Use `--raio-km 1.0` (o padrão do diagnóstico) no primeiro teste. **São Paulo tem malha muito densa**: com 3 km o número de nós pode chegar a dezenas de milhares, e a elevação é buscada em lotes de 100 (centenas de chamadas à API gratuita). O sistema recusa malhas acima de 8000 nós, com uma mensagem pedindo para reduzir o raio, antes de gastar essas chamadas.

**3. Interprete o resultado.** Código de saída `0` = todas as verificações críticas passaram; `1` = alguma falhou; `2` = OSMnx não instalado. As verificações: OSMnx instalado; malha viária **real** (fonte `osmnx`, com nº de nós/arestas e tempo); nomes de via reais (% de arestas nomeadas); elevação (≥ 90% de cobertura = PASS); corpos hídricos **consultados** (zero pontos com consulta bem-sucedida é PASS: significa "não há água mapeada", e é diferente de falha); alagamento avaliado (completo = PASS, parcial = AVISO, não avaliado = FALHA); e o pipeline completo.

**4. Atenção: a chuva do diagnóstico é simulada** (enchente crítica a partir de +12 h), para exercitar o alagamento e o corte de rota mesmo num dia de tempo bom. Por isso o alerta impresso **não é uma previsão real**, e o relatório avisa. Para usar a previsão de hoje: `--usar-previsao-real` (nesse caso, num dia calmo, é esperado que não haja alerta).

**5. Para rodar o servidor exigindo malha real**, em vez de cair na grade:

```bash
# Linux / macOS
export AIGIS_EXIGIR_MALHA_REAL=1
export AIGIS_RAIO_BUSCA_KM=1.0
python -m aigis.main serve --with-scheduler
```
```powershell
# Windows (PowerShell)
$env:AIGIS_EXIGIR_MALHA_REAL="1"
$env:AIGIS_RAIO_BUSCA_KM="1.0"
python -m aigis.main serve --with-scheduler
```

| Variável | Efeito |
|----------|--------|
| `AIGIS_EXIGIR_MALHA_REAL=1` | desliga o fallback sintético: sem malha real, `/risk/{id}/hyperlocal` devolve `aviso` com o motivo, em vez de uma análise de grade |
| `AIGIS_RAIO_BUSCA_KM` | raio da malha (limitado a 0,2–5 km; padrão 3) |

Reinicie o servidor ao mudar as variáveis. Com o modo ligado, o campo `fonte_malha` da resposta deve ser `"osmnx"`.

**O que nunca foi verificado.** O diagnóstico e o modo "exigir real" são testados com um OSM **simulado**: o OSMnx real, o Overpass e a API de elevação nunca foram chamados durante o desenvolvimento (o ambiente não tinha rede). A primeira execução real é, portanto, o primeiro teste de verdade; é para isso que o diagnóstico existe. O Overpass público é um serviço compartilhado e às vezes instável: uma FALHA na malha pode ser só indisponibilidade momentânea (tente de novo em alguns minutos).

**Primeira execução com OSMnx — o que verificar.** (Use `python -m aigis.diagnostico_osm`, seção 14.5, que faz estas verificações automaticamente.) Esta parte do código foi escrita sem acesso à rede e nunca rodou contra o OpenStreetMap. Ao instalar `osmnx` pela primeira vez, rode `GET /risk/{id}/hyperlocal` e confira que: `fonte_malha` é `"osmnx"` (e não `"grade_sintetica"`, o que indicaria que a chamada falhou e o fallback assumiu — o motivo aparece no log como `OSMnx indisponivel ou falhou`); `cobertura_declividade_pct` está próxima de 100; e o nome da via citado no alerta existe de fato no mapa. Para o alagamento, confira em `alagamento`: `agua_consultada` deve ser `true` (se for `false`, a consulta de corpos hídricos falhou e o motivo está no log como `Consulta de corpos hidricos falhou`), `pontos_agua` deve ser maior que zero em uma região com rio ou córrego mapeado, e `executada` deve ser `true`. O código trata `InsufficientResponseError` do OSMnx como "consulta bem-sucedida sem água" (`[]`), e qualquer outra exceção como "não sei" (`None`); como isso nunca rodou contra o OSMnx real, vale confirmar que a sua versão se comporta assim. A primeira chamada por região é lenta (a malha de 3 km pode ter milhares de nós, e a elevação é buscada em lotes de 100); as seguintes reutilizam o cache de 24 h.

---

## 15. Extensões futuras sugeridas

- Modelo de aprendizado de máquina treinado sobre o histórico acumulado pelo próprio A.I.GIS (a tabela `risk_history` já foi projetada para servir como base de treinamento).
- Ingestão de imagens de satélite (ex.: NASA FIRMS para focos de incêndio ativos, Sentinel Hub para umidade do solo por sensoriamento remoto de alta resolução).
- Integração direta com sistemas de defesa civil nacionais via webhook, conforme seção 7.
- Autenticação e controle de acesso no painel web, caso o sistema passe a expor regiões ou alertas restritos a determinados usuários.

---

## 16. Aviso legal

Este sistema é uma ferramenta de apoio à decisão e não substitui os canais oficiais de defesa civil, meteorologia e sismologia de cada país. Nenhuma decisão de evacuação ou resposta emergencial deve se basear exclusivamente nos escores gerados por este sistema.
