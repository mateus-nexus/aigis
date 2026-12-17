/*
 * offline-ui.js — camada de interface do Dead-Network Resilience Protocol.
 *
 * Responsabilidades:
 *  1. Guardar no dispositivo (localStorage, JSON compacto) o "bundle" de
 *     cada regiao, obtido de GET /risk/{id}/offline-bundle enquanto ha rede.
 *  2. Detectar a perda de conexao. navigator.onLine sozinho NAO basta: ele
 *     fica "true" em uma rede local sem internet, que e exatamente o que
 *     acontece quando a torre ou a fibra caem. Por isso ha tambem um
 *     heartbeat em GET /health (que o service worker nunca serve do cache).
 *  3. Sem conexao, recalcular o risco a cada 15 s com o relogio do
 *     dispositivo (offline-engine.js) e mostrar banner, painel e alertas
 *     sonoros/visuais.
 *
 * Este arquivo e carregado ANTES do Leaflet e nao depende dele nem de
 * nenhuma outra parte da pagina: se o mapa falhar ao carregar sem rede, o
 * modo offline continua operando.
 *
 * LAYOUT: nada aqui flutua sobre o cabecalho da pagina. Os controles sao UM botao
 * compacto ("Modo offline") no slot #aigis-offline-slot do cabecalho, com um menu
 * que abre sob demanda; o painel de risco (so com a rede caida) e posicionado
 * ABAIXO do cabecalho, pela altura real dele. Sem o slot, o botao vai para o
 * canto inferior direito.
 *
 * Limitacao conhecida: navegadores so liberam audio apos um gesto do
 * usuario. O botao "Ativar alertas sonoros" existe por isso — ative-o
 * enquanto ainda ha conexao. Tiles do mapa nao sao guardados offline.
 */
(function (raiz, fabrica) {
  var api = fabrica(raiz);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    raiz.AIGIS_OFFLINE = api;
    if (typeof document !== 'undefined' && !raiz.AIGIS_OFFLINE_SEM_AUTOINIT) api.iniciar();
  }
})(typeof self !== 'undefined' ? self : this, function (raiz) {
  'use strict';

  var PREFIXO = 'aigis.offline.bundle.';
  var VALIDADE_BUNDLE_MS = 20 * 60 * 1000; // rebusca se o bundle tem mais de 20 min e ha rede
  var HEARTBEAT_MS = 20 * 1000;
  var RECALCULO_MS = 15 * 1000;
  var REPETIR_SOM_MS = 120 * 1000;
  var ORDEM = { BAIXO: 0, MODERADO: 1, ALTO: 2, CRITICO: 3 };

  var estado = {
    regiaoAtiva: null,
    offline: false,
    somAtivo: false,
    audioCtx: null,
    ultimoSomMs: 0,
    falhas: 0,
    estimativaAnterior: null,
    timerRecalculo: null,
    elementos: null
  };

  // ------------------------------------------------------------------
  // Funcoes puras (testaveis em Node)
  // ------------------------------------------------------------------

  /** Decide se deve tocar o alerta sonoro agora: borda de subida, subida de nivel ou repeticao. */
  function decidirAlertaSonoro(anterior, atual, ultimoSomMs, agoraMs) {
    if (!atual || !atual.alerta) return false;
    if (!anterior || !anterior.alerta) return true;
    if (ORDEM[atual.nivel] > ORDEM[anterior.nivel]) return true;
    return (agoraMs - ultimoSomMs) >= REPETIR_SOM_MS;
  }

  /** Texto legivel para a idade dos dados ("ha 3,2 h" / "ha 25 min"). */
  function formatarIdade(horas) {
    if (horas < 1) return 'ha ' + Math.max(1, Math.round(horas * 60)) + ' min';
    return 'ha ' + horas.toFixed(1).replace('.', ',') + ' h';
  }

  /** Texto da contagem regressiva ate o corte da rota. */
  function formatarContagem(restanteH) {
    if (restanteH < 0) return 'janela de evacuacao encerrada';
    var h = Math.floor(restanteH);
    var m = Math.round((restanteH - h) * 60);
    if (m === 60) { h += 1; m = 0; }
    return 'faltam ' + h + ' h ' + (m < 10 ? '0' : '') + m + ' min';
  }

  // ------------------------------------------------------------------
  // Armazenamento local
  // ------------------------------------------------------------------

  function salvarBundle(bundle) {
    try {
      raiz.localStorage.setItem(PREFIXO + bundle.region_id, JSON.stringify(bundle));
      return true;
    } catch (e) {
      return false; // cota cheia ou armazenamento bloqueado: segue sem cache
    }
  }

  function lerBundle(regionId) {
    try {
      var bruto = raiz.localStorage.getItem(PREFIXO + regionId);
      return bruto ? JSON.parse(bruto) : null;
    } catch (e) {
      return null;
    }
  }

  function regioesEmCache() {
    var ids = [];
    try {
      for (var i = 0; i < raiz.localStorage.length; i++) {
        var chave = raiz.localStorage.key(i);
        if (chave && chave.indexOf(PREFIXO) === 0) ids.push(chave.slice(PREFIXO.length));
      }
    } catch (e) { /* ignora */ }
    return ids;
  }

  // ------------------------------------------------------------------
  // Rede
  // ------------------------------------------------------------------

  function fetchComTimeout(url, ms, opcoes) {
    var controle = new AbortController();
    var timer = setTimeout(function () { controle.abort(); }, ms);
    var cfg = Object.assign({ cache: 'no-store', signal: controle.signal }, opcoes || {});
    return fetch(url, cfg).then(function (r) { clearTimeout(timer); return r; },
                                function (e) { clearTimeout(timer); throw e; });
  }

  function buscarBundle(regionId) {
    return fetchComTimeout('/risk/' + encodeURIComponent(regionId) + '/offline-bundle', 40000)
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (bundle) { salvarBundle(bundle); atualizarChip(); return bundle; });
  }

  function verificarConexao() {
    if (raiz.navigator && raiz.navigator.onLine === false) return Promise.resolve(false);
    return fetchComTimeout('/health', 5000).then(function (r) { return r.ok; }, function () { return false; });
  }

  function definirOffline(valor) {
    if (estado.offline === valor) return;
    estado.offline = valor;
    estado.estimativaAnterior = null;
    if (valor) {
      recalcular();
      estado.timerRecalculo = setInterval(recalcular, RECALCULO_MS);
    } else {
      clearInterval(estado.timerRecalculo);
      estado.timerRecalculo = null;
      esconderPainel();
      if (estado.regiaoAtiva) aoSelecionarRegiao(estado.regiaoAtiva);
    }
    atualizarChip();
  }

  /**
   * Histerese: um unico /health lento nao declara offline (evita alarme falso e
   * oscilacao do painel). Duas falhas seguidas declaram, exceto quando o proprio
   * navegador ja informa que esta sem rede ou na verificacao inicial (`imediato`),
   * quando a primeira falha ja vale.
   */
  function atualizarConexao(ok, navegadorOffline, imediato) {
    if (ok) { estado.falhas = 0; definirOffline(false); return; }
    estado.falhas += 1;
    if (navegadorOffline || imediato || estado.falhas >= 2) definirOffline(true);
  }

  function checar(imediato) {
    return verificarConexao().then(function (ok) {
      atualizarConexao(ok, !!(raiz.navigator && raiz.navigator.onLine === false), imediato);
    });
  }

  function aoSelecionarRegiao(regionId) {
    estado.regiaoAtiva = regionId;
    if (estado.offline) { recalcular(); return; }
    var existente = lerBundle(regionId);
    var idadeMs = existente ? Date.now() - Date.parse(existente.gerado_em) : Infinity;
    if (idadeMs > VALIDADE_BUNDLE_MS) {
      buscarBundle(regionId).catch(function () { /* sem cache novo; segue com o existente */ });
    }
  }

  function prepararTodas(aoProgredir) {
    return fetchComTimeout('/regions', 10000)
      .then(function (r) { return r.json(); })
      .then(function (regioes) {
        var feitas = 0;
        return regioes.reduce(function (cadeia, regiao) {
          return cadeia.then(function () {
            return buscarBundle(regiao.id).catch(function () { /* continua com as demais */ })
              .then(function () { feitas += 1; if (aoProgredir) aoProgredir(feitas, regioes.length); });
          });
        }, Promise.resolve()).then(function () { return { total: regioes.length, feitas: feitas }; });
      });
  }

  // ------------------------------------------------------------------
  // Som
  // ------------------------------------------------------------------

  function ativarSom() {
    try {
      var Ctx = raiz.AudioContext || raiz.webkitAudioContext;
      if (!Ctx) return false;
      if (!estado.audioCtx) estado.audioCtx = new Ctx();
      if (estado.audioCtx.state === 'suspended') estado.audioCtx.resume();
      estado.somAtivo = true;
      tocarBip(); // confirma ao usuario que o som funciona
      return true;
    } catch (e) {
      return false;
    }
  }

  function tocarBip() {
    if (!estado.audioCtx) return;
    var ctx = estado.audioCtx;
    for (var i = 0; i < 3; i++) {
      var osc = ctx.createOscillator();
      var ganho = ctx.createGain();
      osc.type = 'square';
      osc.frequency.value = 880;
      ganho.gain.value = 0.15;
      osc.connect(ganho);
      ganho.connect(ctx.destination);
      var inicio = ctx.currentTime + i * 0.35;
      osc.start(inicio);
      osc.stop(inicio + 0.2);
    }
    if (raiz.navigator && raiz.navigator.vibrate) raiz.navigator.vibrate([200, 100, 200, 100, 200]);
  }

  // ------------------------------------------------------------------
  // Calculo local + interface
  // ------------------------------------------------------------------

  function recalcular() {
    if (!estado.offline || !estado.regiaoAtiva) { esconderPainel(); return; }
    var bundle = lerBundle(estado.regiaoAtiva);
    if (!bundle) { mostrarSemCache(); return; }
    var motor = raiz.AIGIS_OFFLINE_ENGINE;
    if (!motor) return;

    var agora = Date.now();
    var estimativa = motor.estimarRiscoOffline(bundle, new Date(agora));
    var tocar = decidirAlertaSonoro(estado.estimativaAnterior, estimativa, estado.ultimoSomMs, agora);
    if (tocar) {
      estado.ultimoSomMs = agora;
      if (estado.somAtivo) tocarBip();
    }
    estado.estimativaAnterior = estimativa;
    renderizarPainel(bundle, estimativa);
  }

  var COR = { BAIXO: '#00f59b', MODERADO: '#ffb703', ALTO: '#ff7a1a', CRITICO: '#ff3366' };
  var NOME = { enchente: 'Enchente', tempestade: 'Tempestade', onda_de_calor: 'Onda de calor',
               seca: 'Seca', incendio: 'Incendio', sismo_replica: 'Replica sismica' };

  function el(tag, classe, texto) {
    var e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texto !== undefined) e.textContent = texto;
    return e;
  }

  var ESTILO =
    // Botao unico e compacto: NAO flutua sobre nada. Dentro do cabecalho ocupa o fluxo normal do layout.
    '#aigis-off-chip{position:relative;display:inline-block;font:11px/1.2 ui-monospace,monospace}' +
    // Fallback (pagina sem o slot do cabecalho): canto inferior direito, nunca sobre o cabecalho.
    '#aigis-off-chip.flutuante{position:fixed;right:12px;bottom:12px;z-index:9998}' +
    '.aigis-off-gatilho{font:inherit;color:#A6B2CC;background:#182644;border:1px solid #28395E;' +
    'border-radius:4px;padding:6px 10px;cursor:pointer;white-space:nowrap}' +
    '.aigis-off-gatilho::after{content:"";display:inline-block;width:5px;height:5px;' +
    'border-right:1.5px solid currentColor;border-bottom:1.5px solid currentColor;' +
    'transform:rotate(45deg);margin-left:8px;position:relative;top:-2px}' +
    '.aigis-off-gatilho:hover{border-color:#6B7A9C}' +
    '.aigis-off-gatilho.offline{color:#ffb703;border-color:#ffb703;font-weight:600}' +
    '#aigis-off-menu{display:none;position:absolute;top:calc(100% + 6px);right:0;width:250px;z-index:9999;' +
    'box-sizing:border-box;background:rgba(11,15,25,.97);border:1px solid #1e293b;border-radius:6px;' +
    'padding:10px;box-shadow:0 10px 30px rgba(0,0,0,.45);color:#E7ECF5}' +
    '#aigis-off-chip.flutuante #aigis-off-menu{top:auto;bottom:calc(100% + 6px)}' +
    '#aigis-off-menu.aberto{display:block}' +
    '#aigis-off-menu .resumo{color:#A6B2CC;line-height:1.6;margin-bottom:4px}' +
    '#aigis-off-menu .nota{color:#6B7A9C;font-size:10px;line-height:1.5;margin-top:8px}' +
    '#aigis-off-menu button{display:block;width:100%;margin-top:6px;font:inherit;color:#E7ECF5;' +
    'background:#182644;border:1px solid #28395E;border-radius:3px;padding:6px 8px;cursor:pointer;text-align:left}' +
    '#aigis-off-menu button:disabled{opacity:.5;cursor:default}' +
    // Painel de risco offline: so aparece com a rede caida; o `top` e definido por JS, abaixo do cabecalho.
    '#aigis-off-painel{position:fixed;top:8px;left:50%;transform:translateX(-50%);z-index:9999;' +
    'width:min(380px,94vw);max-height:70vh;overflow:auto;display:none;color:#E7ECF5;' +
    'font:13px/1.45 system-ui,sans-serif;background:rgba(11,15,25,.95);border:2px solid #ffb703;' +
    'border-radius:8px;padding:12px}' +
    '#aigis-off-painel.alerta{border-color:#ff3366;animation:aigis-off-pisca 1s ease-in-out infinite}' +
    '@keyframes aigis-off-pisca{0%,100%{box-shadow:0 0 0 0 #ff3366}50%{box-shadow:0 0 14px 2px #ff3366}}' +
    '#aigis-off-painel h4{margin:0 0 6px;font-size:12px;letter-spacing:.05em;color:#ffb703}' +
    '#aigis-off-painel .mono{font-family:ui-monospace,monospace}' +
    '#aigis-off-painel .linha{display:flex;justify-content:space-between;gap:10px;margin:2px 0}' +
    '#aigis-off-painel .aviso{color:#ffb703;font-size:12px;margin-top:6px}' +
    '#aigis-off-painel pre{white-space:pre-wrap;font:12px/1.4 ui-monospace,monospace;margin:6px 0 0;' +
    'color:#A6B2CC}';

  /** Topo (px) logo abaixo do cabecalho da pagina, para o painel offline nunca cobri-lo. */
  function topoAbaixoDoCabecalho(doc) {
    doc = doc || raiz.document;
    var cab = doc && doc.querySelector ? doc.querySelector('header') : null;
    var base = cab && cab.getBoundingClientRect ? cab.getBoundingClientRect().bottom : 0;
    return Math.max(8, Math.round(base) + 8);
  }

  function montarInterface() {
    if (estado.elementos) return estado.elementos;
    var doc = raiz.document;
    var estilo = doc.createElement('style');
    estilo.textContent = ESTILO;
    doc.head.appendChild(estilo);

    var chip = el('div');
    chip.id = 'aigis-off-chip';
    var gatilho = el('button', 'aigis-off-gatilho', 'Modo offline');
    gatilho.type = 'button';
    gatilho.setAttribute('aria-haspopup', 'true');
    gatilho.setAttribute('aria-expanded', 'false');

    var menu = el('div');
    menu.id = 'aigis-off-menu';
    menu.setAttribute('role', 'menu');
    var resumo = el('div', 'resumo', '');
    var btnSom = el('button', null, 'Ativar alertas sonoros');
    btnSom.type = 'button';
    var btnPrep = el('button', null, 'Preparar offline (todas as regioes)');
    btnPrep.type = 'button';
    var nota = el('div', 'nota', 'Faca isto enquanto ha conexao: o audio so e liberado apos um clique e o cache so se forma com rede.');
    menu.appendChild(resumo);
    menu.appendChild(btnSom);
    menu.appendChild(btnPrep);
    menu.appendChild(nota);
    chip.appendChild(gatilho);
    chip.appendChild(menu);

    // Dentro do cabecalho (slot no fluxo do layout) sempre que existir; senao, canto inferior direito.
    var slot = doc.getElementById('aigis-offline-slot');
    if (slot) {
      slot.appendChild(chip);
    } else {
      chip.className = 'flutuante';
      doc.body.appendChild(chip);
    }

    function aberto() { return menu.classList.contains('aberto'); }
    function definirAberto(valor) {
      if (valor) menu.classList.add('aberto'); else menu.classList.remove('aberto');
      gatilho.setAttribute('aria-expanded', valor ? 'true' : 'false');
    }
    gatilho.addEventListener('click', function () { definirAberto(!aberto()); });
    doc.addEventListener('click', function (e) { if (aberto() && !chip.contains(e.target)) definirAberto(false); });
    doc.addEventListener('keydown', function (e) { if (e.key === 'Escape') definirAberto(false); });

    btnSom.addEventListener('click', function () {
      btnSom.textContent = ativarSom() ? 'Alertas sonoros: ativos' : 'Som indisponivel neste navegador';
    });
    btnPrep.addEventListener('click', function () {
      btnPrep.disabled = true;
      prepararTodas(function (f, t) { btnPrep.textContent = 'Preparando ' + f + '/' + t + '...'; })
        .then(function (r) {
          btnPrep.textContent = 'Pronto: ' + r.feitas + '/' + r.total + ' regioes';
          btnPrep.disabled = false;
          atualizarChip();
        }, function () {
          btnPrep.textContent = 'Falhou: tente com conexao';
          btnPrep.disabled = false;
        });
    });

    var painel = el('div');
    painel.id = 'aigis-off-painel';
    doc.body.appendChild(painel);
    estado.elementos = { chip: chip, gatilho: gatilho, menu: menu, resumo: resumo, painel: painel, definirAberto: definirAberto };
    return estado.elementos;
  }

  function atualizarChip() {
    if (typeof document === 'undefined') return;
    var e = montarInterface();
    var n = regioesEmCache().length;
    e.gatilho.textContent = estado.offline ? 'MODO OFFLINE' : 'Modo offline (' + (n > 0 ? n + ' em cache' : 'sem cache') + ')';
    if (estado.offline) e.gatilho.classList.add('offline'); else e.gatilho.classList.remove('offline');
    e.resumo.textContent = (estado.offline
      ? 'Conexao: PERDIDA. O risco e calculado localmente pelo relogio do dispositivo.'
      : 'Conexao: ativa.') + ' Em cache: ' + (n > 0 ? n + ' regiao(oes).' : 'nada ainda.');
  }

  function esconderPainel() {
    if (estado.elementos) estado.elementos.painel.style.display = 'none';
  }

  function mostrarSemCache() {
    var p = montarInterface().painel;
    p.style.top = topoAbaixoDoCabecalho() + 'px';
    p.className = '';
    p.replaceChildren(el('h4', null, 'MODO OFFLINE — SEM DADOS EM CACHE'),
      el('div', 'aviso', 'Nenhum bundle salvo para esta regiao. Antes de perder a conexao, selecione a regiao ' +
        'ou use "Preparar offline (todas)".'));
    p.style.display = 'block';
  }

  function renderizarPainel(bundle, est) {
    var p = montarInterface().painel;
    p.style.top = topoAbaixoDoCabecalho() + 'px';
    var cor = COR[est.nivel] || '#ffb703';
    p.className = est.alerta ? 'alerta' : '';
    p.style.borderColor = est.alerta ? '' : cor;

    var gerado = new Date(Date.parse(bundle.gerado_em));
    var hh = ('0' + gerado.getHours()).slice(-2) + ':' + ('0' + gerado.getMinutes()).slice(-2);
    var filhos = [];
    filhos.push(el('h4', null, 'MODO OFFLINE — ' + bundle.region_nome));
    filhos.push(el('div', null, 'Dados de ' + hh + ' (' + formatarIdade(est.decorrido_h) +
      ') · fidelidade reduzida · relogio do dispositivo'));

    var nivel = el('div', 'linha');
    var rotulo = el('strong', 'mono', est.nivel + ' · ' + est.escore_composto.toFixed(1));
    rotulo.style.color = cor;
    nivel.appendChild(el('span', null, 'Risco estimado'));
    nivel.appendChild(rotulo);
    filhos.push(nivel);

    Object.keys(est.ameacas).forEach(function (tipo) {
      var l = el('div', 'linha');
      l.appendChild(el('span', null, NOME[tipo] || tipo));
      l.appendChild(el('span', 'mono', est.ameacas[tipo].toFixed(1)));
      filhos.push(l);
    });

    if (est.intensidade) {
      var chuva = est.intensidade.precip_mm_h;
      var vento = est.intensidade.vento_kmh;
      filhos.push(el('div', 'linha mono', 'Hora atual: ' + (chuva === null ? '?' : chuva) + ' mm/h · rajada ' +
        (vento === null ? '?' : vento) + ' km/h'));
    }
    if (est.piso_aplicado) {
      filhos.push(el('div', 'aviso', 'Nivel elevado pela intensidade da chuva/vento na hora atual.'));
    }
    if (est.isolamento) {
      var iso = el('div', 'linha');
      iso.appendChild(el('span', null, 'Rota de saida'));
      var c = el('strong', 'mono', formatarContagem(est.isolamento.restante_h));
      c.style.color = est.isolamento.restante_h >= 0 && est.isolamento.restante_h <= 6 ? '#ff3366' : '#E7ECF5';
      iso.appendChild(c);
      filhos.push(iso);
    }
    if (bundle.alerta_hiperlocal && bundle.alerta_hiperlocal.mensagem_detalhada) {
      filhos.push(el('pre', null, bundle.alerta_hiperlocal.mensagem_detalhada));
    }
    if (est.expirado) {
      filhos.push(el('div', 'aviso', 'DADOS EXPIRADOS: a projecao salva terminou. O valor mostrado e o do ' +
        'ultimo horizonte conhecido, nao uma previsao. Reconecte assim que possivel.'));
    }
    if (est.relogio_inconsistente) {
      filhos.push(el('div', 'aviso', 'O relogio do dispositivo parece estar atrasado em relacao aos dados salvos.'));
    }
    p.replaceChildren.apply(p, filhos);
    p.style.display = 'block';
  }

  // ------------------------------------------------------------------
  // Inicializacao
  // ------------------------------------------------------------------

  function iniciar() {
    if ('serviceWorker' in raiz.navigator) {
      raiz.navigator.serviceWorker.register('/sw.js').catch(function () { /* HTTP simples: segue sem SW */ });
    }
    raiz.addEventListener('offline', function () { definirOffline(true); });
    raiz.addEventListener('online', function () { checar(false); });
    setInterval(function () { checar(false); }, HEARTBEAT_MS);
    checar(true).then(atualizarChip);
    if (raiz.document.readyState === 'loading') {
      raiz.document.addEventListener('DOMContentLoaded', atualizarChip);
    } else {
      atualizarChip();
    }
  }

  return {
    iniciar: iniciar,
    aoSelecionarRegiao: aoSelecionarRegiao,
    prepararTodas: prepararTodas,
    buscarBundle: buscarBundle,
    lerBundle: lerBundle,
    salvarBundle: salvarBundle,
    decidirAlertaSonoro: decidirAlertaSonoro,
    atualizarConexao: atualizarConexao,
    montarInterface: montarInterface,
    atualizarChip: atualizarChip,
    recalcular: recalcular,
    topoAbaixoDoCabecalho: topoAbaixoDoCabecalho,
    regioesEmCache: regioesEmCache,
    _estado: estado,
    formatarIdade: formatarIdade,
    formatarContagem: formatarContagem
  };
});
