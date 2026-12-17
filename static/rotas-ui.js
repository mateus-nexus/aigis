/*
 * rotas-ui.js — bloco "Rotas de saida e alagamento" do painel lateral.
 *
 * Duas pecas, ambas sem dependencia de DOM, Leaflet ou rede (testaveis em Node):
 *   - renderizarBlocoRotas(estado, opcoes): devolve o HTML do bloco.
 *   - criarGerenciador({fetchFn, aoMudar}): busca GET /risk/{id}/hyperlocal sob
 *     demanda e guarda o resultado por regiao (cache + sem requisicoes duplicadas).
 *
 * Por que sob demanda e nao automatico: a analise monta a malha viaria,
 * consulta elevacao e corpos hidricos; a primeira de uma regiao pode levar de
 * varios segundos a alguns minutos. Dispara-la a cada selecao de regiao
 * sobrecarregaria as APIs publicas.
 *
 * SEGURANCA: nomes de rua vem do OpenStreetMap, que qualquer pessoa edita. Todo
 * texto dinamico passa por escaparHtml() antes de entrar em innerHTML.
 *
 * REDACAO: este bloco nunca afirma que a rota esta livre. O melhor que diz e que
 * a analise nao identificou corte, com o que foi e o que nao foi avaliado.
 */
(function (raiz, fabrica) {
  var api = fabrica();
  if (typeof module === 'object' && module.exports) { module.exports = api; } else { raiz.AIGIS_ROTAS_UI = api; }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var VALIDADE_ANALISE_MS = 30 * 60 * 1000;
  var NOME_CAUSA = { alagamento: 'alagamento', deslizamento: 'risco de deslizamento', tempestade: 'queda de arvores e postes' };

  function escaparHtml(t) {
    return String(t === null || t === undefined ? '' : t)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function hhmm(ms) {
    var d = new Date(ms);
    return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
  }

  function rotuloHorizonte(h) { return Number(h) === 0 ? 'Agora' : '+' + Number(h) + 'h'; }

  function botao(regionId, texto, forcar) {
    return '<button class="btn-action rotas-btn" data-acao="analisar-rotas" data-regiao="' + escaparHtml(regionId) +
      '"' + (forcar ? ' data-forcar="1"' : '') + '>' + escaparHtml(texto) + '</button>';
  }

  function moldura(corpo) {
    return '<div class="rotas-card">' +
      '<div class="rotas-head"><span class="rotas-title">Rotas de saida e alagamento</span>' + corpo.badge + '</div>' +
      '<div class="rotas-sub">Analise a partir de agora; independe do horizonte escolhido na linha do tempo.</div>' +
      corpo.html + '</div>';
  }

  function badgeMalha(fonte) {
    if (fonte === 'osmnx') return '<span class="rotas-badge real">malha real (OSM)</span>';
    if (fonte === 'grade_sintetica') return '<span class="rotas-badge sim">malha simulada</span>';
    return '<span class="rotas-badge sem">sem malha</span>';
  }

  function linhaRota(iso) {
    if (!iso) return { tipo: 'indisponivel', texto: 'Analise de rota indisponivel (ver aviso).' };
    if (iso.usando_grafo_sintetico) return { tipo: 'indisponivel', texto: 'Analise de rota indisponivel: malha viaria real nao carregada.' };
    if (iso.malha_desconexa) return { tipo: 'inconclusivo', texto: 'Inconclusivo: o ponto nao se conecta a uma zona segura na malha carregada (nao e achado de risco).' };
    var h = iso.horizonte_isolamento_horas;
    if (h !== null && h !== undefined) {
      var causa = (iso.motivos_isolamento || []).map(function (m) { return NOME_CAUSA[m] || m; }).join(' e ');
      return { tipo: 'corte', texto: (Number(h) === 0 ? 'Rota ja inviavel agora' : 'Rota cortada em ate +' + Number(h) + 'h') + (causa ? ' (' + causa + ')' : '') };
    }
    return { tipo: 'sem-corte', texto: 'Nenhum corte identificado nas proximas 72h (estimativa; nao e garantia)' };
  }

  function blocoAlagamento(dados) {
    var a = dados.alagamento || {};
    var texto, cls;
    if (a.executada && a.completa) { texto = 'avaliado (agua + fundo de vale)'; cls = 'ok'; }
    else if (a.executada) { texto = 'avaliado so parcialmente'; cls = 'parcial'; }
    else { texto = 'NAO avaliado'; cls = 'nao'; }
    var detalhes = [];
    if (typeof a.pontos_agua === 'number') detalhes.push(a.pontos_agua + ' pontos de agua');
    if (typeof a.nos_suscetiveis === 'number') detalhes.push(a.nos_suscetiveis + ' nos suscetiveis');
    var html = '<div class="rotas-linha"><span class="rotas-rotulo">Alagamento</span><strong class="rotas-valor alag-' + cls + '">' + escaparHtml(texto) + '</strong></div>';
    if (detalhes.length) html += '<div class="rotas-nota">' + escaparHtml(detalhes.join(' · ')) + '</div>';
    if (dados.isolamento && dados.isolamento.origem_em_zona_alagavel) {
      html += '<div class="rotas-alerta-ponto">Este ponto esta em zona suscetivel a alagamento.</div>';
    }
    if (a.confianca) html += '<div class="rotas-nota">' + escaparHtml(a.confianca) + '</div>';
    return html;
  }

  function renderizarBlocoRotas(estado, opcoes) {
    opcoes = opcoes || {};
    var regionId = opcoes.regionId;
    var agora = opcoes.agora !== undefined ? opcoes.agora : Date.now();
    var fase = estado && estado.fase ? estado.fase : 'ocioso';

    if (fase === 'ocioso') {
      return moldura({ badge: '', html: '<div class="rotas-nota">Calcula o tempo ate o isolamento da rota de saida, o risco de alagamento ' +
        'do ponto e o alerta hiperlocal. A primeira analise de uma regiao pode levar de varios segundos a alguns minutos.</div>' +
        botao(regionId, 'Analisar rotas de saida', false) });
    }
    if (fase === 'carregando') {
      return moldura({ badge: '', html: '<div class="rotas-carregando">Analisando malha viaria, relevo e corpos hidricos...</div>' +
        '<div class="rotas-nota">A primeira analise de uma regiao e a mais lenta; as seguintes reaproveitam a malha.</div>' });
    }
    if (fase === 'erro') {
      return moldura({ badge: '', html: '<div class="rotas-aviso">' + escaparHtml(estado.erro) + '</div>' + botao(regionId, 'Tentar novamente', true) });
    }

    var dados = estado.dados || {};
    var iso = dados.isolamento;
    var rota = linhaRota(iso);
    var html = '<div class="rotas-linha rotas-' + rota.tipo + '"><span class="rotas-rotulo">Rota de saida</span><strong class="rotas-valor">' + escaparHtml(rota.texto) + '</strong></div>';

    if (iso && !iso.usando_grafo_sintetico && !iso.malha_desconexa && iso.detalhes_por_horizonte) {
      var chips = Object.keys(iso.detalhes_por_horizonte).map(Number).sort(function (a, b) { return a - b; }).map(function (h) {
        var corte = iso.detalhes_por_horizonte[String(h)] === true;
        return '<span class="rotas-chip ' + (corte ? 'corte' : 'neutro') + '" title="' + (corte ? 'corte previsto' : 'nenhum corte identificado') + '">' + escaparHtml(rotuloHorizonte(h)) + '</span>';
      }).join('');
      html += '<div class="rotas-chips">' + chips + '</div><div class="rotas-nota">vermelho: corte previsto · cinza: nenhum corte identificado (nao e garantia)</div>';
    }

    html += blocoAlagamento(dados);

    if (dados.aviso) {
      html += '<div class="rotas-aviso">' + String(dados.aviso).split(' | ').map(escaparHtml).join('<br>') + '</div>';
    }
    if (estado.geradoEm !== undefined && agora - estado.geradoEm > VALIDADE_ANALISE_MS) {
      html += '<div class="rotas-aviso">Analise com mais de 30 min; reanalise para atualizar.</div>';
    }

    var alerta = dados.alerta_hiperlocal;
    if (alerta && alerta.mensagem_detalhada) {
      html += '<div class="rotas-alerta"><div class="rotas-rotulo">Alerta hiperlocal</div><pre>' + escaparHtml(alerta.mensagem_detalhada) + '</pre>' +
        (alerta.mensagem_sms ? '<div class="rotas-sms">SMS (' + alerta.mensagem_sms.length + ' car.): ' + escaparHtml(alerta.mensagem_sms) + '</div>' : '') + '</div>';
    } else if (!iso && dados.aviso) {
      html += '<div class="rotas-nota">Sem alerta: analise indisponivel (ver aviso).</div>';
    } else {
      html += '<div class="rotas-nota">Nenhum alerta hiperlocal: sem motivo real para alertar (risco abaixo do limiar e nenhum corte previsto).</div>';
    }

    html += '<div class="rotas-rodape">' + (estado.geradoEm !== undefined ? 'Gerado as ' + hhmm(estado.geradoEm) + ' · ' : '') +
      'proxy de engenharia; nao substitui a Defesa Civil. ' + botao(regionId, 'Reanalisar', true) + '</div>';
    return moldura({ badge: badgeMalha(dados.fonte_malha), html: html });
  }

  function criarGerenciador(cfg) {
    var fetchFn = cfg.fetchFn;
    var aoMudar = cfg.aoMudar || function () {};
    var agora = cfg.agora || Date.now;
    var timeoutMs = cfg.timeoutMs || 120000;
    var estados = {};
    var emVoo = {};

    function obter(id) { return estados[id] || { fase: 'ocioso' }; }

    function analisar(id, forcar) {
      if (emVoo[id]) return emVoo[id];
      var atual = estados[id];
      if (atual && atual.fase === 'ok' && !forcar) return Promise.resolve(atual);
      estados[id] = { fase: 'carregando' };
      aoMudar(id);
      var controle = typeof AbortController !== 'undefined' ? new AbortController() : null;
      var timer = setTimeout(function () { if (controle) controle.abort(); }, timeoutMs);
      var p = Promise.resolve()
        .then(function () { return fetchFn('/risk/' + encodeURIComponent(id) + '/hyperlocal', { cache: 'no-store', signal: controle ? controle.signal : undefined }); })
        .then(function (resp) {
          return resp.json().then(function (c) { return c; }, function () { return null; }).then(function (corpo) {
            if (!resp.ok) throw new Error(corpo && corpo.detail ? String(corpo.detail) : 'HTTP ' + resp.status);
            return corpo;
          });
        })
        .then(function (dados) { estados[id] = { fase: 'ok', dados: dados, geradoEm: agora() }; })
        .catch(function (erro) {
          var abortou = erro && erro.name === 'AbortError';
          estados[id] = { fase: 'erro', erro: abortou
            ? 'A analise excedeu ' + Math.round(timeoutMs / 1000) + ' s sem resposta. Tente novamente.'
            : ((erro && erro.message) || 'falha desconhecida') };
        })
        .then(function () { clearTimeout(timer); delete emVoo[id]; aoMudar(id); return estados[id]; });
      emVoo[id] = p;
      return p;
    }
    return { obter: obter, analisar: analisar };
  }

  return { escaparHtml: escaparHtml, renderizarBlocoRotas: renderizarBlocoRotas, criarGerenciador: criarGerenciador };
});
