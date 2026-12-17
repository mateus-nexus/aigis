// Testa static/rotas-ui.js (renderizacao do bloco + gerenciador de requisicoes).
const assert = require('assert');
const path = require('path');
const ui = require(path.join(__dirname, '..', '..', 'static', 'rotas-ui.js'));

const AGORA = Date.UTC(2026, 9, 8, 14, 5);  // executado com TZ=UTC => "14:05"
const render = (estado, id = 'caraguatatuba_br') => ui.renderizarBlocoRotas(estado, { regionId: id, agora: AGORA });
const ok = (dados, extra = {}) => Object.assign({ fase: 'ok', dados, geradoEm: AGORA }, extra);

const ISO_BASE = (o = {}) => Object.assign({
  usando_grafo_sintetico: false, malha_desconexa: false, horizonte_isolamento_horas: null, motivos_isolamento: [],
  detalhes_por_horizonte: { '0': false, '12': false, '24': false, '48': false, '72': false }, origem_em_zona_alagavel: false,
}, o);
const ALAG = { executada: true, completa: true, pontos_agua: 12, nos_suscetiveis: 5, confianca: 'baixa: relevo de DEM de ~90 m' };

(async () => {
  assert.strictEqual(ui.escaparHtml(`<img src=x onerror="alert('1')"> & co`), '&lt;img src=x onerror=&quot;alert(&#39;1&#39;)&quot;&gt; &amp; co');
  assert.strictEqual(ui.escaparHtml(null), '');

  let h = render({ fase: 'ocioso' });
  assert.ok(h.includes('data-acao="analisar-rotas"') && h.includes('data-regiao="caraguatatuba_br"') && h.includes('Analisar rotas de saida'));
  assert.ok(h.includes('alguns minutos'), 'avisa que a primeira analise e lenta');
  assert.ok(render({ fase: 'ocioso' }, 'x"onclick="alert(1)').includes('data-regiao="x&quot;onclick=&quot;alert(1)"'), 'id da regiao escapado no atributo');
  h = render({ fase: 'carregando' });
  assert.ok(h.includes('Analisando malha viaria') && !h.includes('<button'), 'durante a carga nao ha botao (evita cliques duplicados)');
  h = render({ fase: 'erro', erro: 'Fonte <b>indisponivel</b>' });
  assert.ok(h.includes('Fonte &lt;b&gt;indisponivel&lt;/b&gt;') && h.includes('Tentar novamente') && h.includes('data-forcar="1"'));

  h = render(ok({ fonte_malha: 'osmnx', alagamento: ALAG, aviso: null,
    isolamento: ISO_BASE({ horizonte_isolamento_horas: 24, motivos_isolamento: ['alagamento'], detalhes_por_horizonte: { '0': false, '12': false, '24': true, '48': true, '72': true } }),
    alerta_hiperlocal: { mensagem_detalhada: 'ALERTA VERMELHO\n- A rota pela Rua X deve ser cortada.', mensagem_sms: '[A.I.GIS] X. Rota cortada.' } }));
  assert.ok(h.includes('Rota cortada em ate +24h (alagamento)'));
  assert.ok(h.includes('rotas-badge real') && h.includes('malha real (OSM)'));
  assert.strictEqual((h.match(/rotas-chip corte/g) || []).length, 3, 'chips de corte em +24h, +48h e +72h');
  assert.strictEqual((h.match(/rotas-chip neutro/g) || []).length, 2);
  assert.ok(h.indexOf('>Agora<') < h.indexOf('>+12h<') && h.indexOf('>+12h<') < h.indexOf('>+72h<'), 'chips em ordem numerica');
  assert.ok(h.includes('SMS (') && h.includes('Alerta hiperlocal') && h.includes('Gerado as 14:05') && h.includes('Reanalisar'));
  assert.ok(h.includes('avaliado (agua + fundo de vale)') && h.includes('12 pontos de agua') && h.includes('5 nos suscetiveis'));
  assert.ok(h.includes('relevo de DEM de ~90 m'), 'mostra a ressalva de confianca');
  assert.ok(render(ok({ fonte_malha: 'osmnx', alagamento: ALAG, isolamento: ISO_BASE({ horizonte_isolamento_horas: 0, motivos_isolamento: ['alagamento', 'deslizamento'] }) }))
    .includes('Rota ja inviavel agora (alagamento e risco de deslizamento)'));

  const semCorte = render(ok({ fonte_malha: 'osmnx', alagamento: ALAG, isolamento: ISO_BASE(), alerta_hiperlocal: null }));
  assert.ok(semCorte.includes('Nenhum corte identificado nas proximas 72h (estimativa; nao e garantia)'));
  assert.ok(semCorte.includes('Nenhum alerta hiperlocal'));

  assert.ok(render(ok({ fonte_malha: 'osmnx', isolamento: ISO_BASE(), alagamento: { executada: true, completa: false } })).includes('avaliado so parcialmente'));
  const naoAval = render(ok({ fonte_malha: 'osmnx', isolamento: ISO_BASE(), alagamento: { executada: false, completa: false } }));
  assert.ok(naoAval.includes('NAO avaliado') && naoAval.includes('alag-nao'));
  assert.ok(render(ok({ fonte_malha: 'osmnx', isolamento: ISO_BASE(), alagamento: {} })).includes('NAO avaliado'), 'sem dado algum = nao avaliado, nunca "sem alagamento"');
  assert.ok(render(ok({ fonte_malha: 'osmnx', alagamento: ALAG, isolamento: ISO_BASE({ origem_em_zona_alagavel: true }) })).includes('Este ponto esta em zona suscetivel a alagamento'));

  const sint = render(ok({ fonte_malha: 'grade_sintetica', alagamento: {}, isolamento: ISO_BASE({ usando_grafo_sintetico: true, horizonte_isolamento_horas: 12 }) }));
  assert.ok(sint.includes('malha viaria real nao carregada') && sint.includes('malha simulada'));
  assert.ok(!sint.includes('Rota cortada') && !sint.includes('rotas-chip'), 'grade sintetica nao mostra corte nem horizonte');
  const desc = render(ok({ fonte_malha: 'osmnx', alagamento: ALAG, isolamento: ISO_BASE({ malha_desconexa: true }) }));
  assert.ok(desc.includes('Inconclusivo') && desc.includes('nao e achado de risco') && !desc.includes('rotas-chip'));

  const indisp = render(ok({ fonte_malha: null, isolamento: null, alerta_hiperlocal: null, alagamento: {}, aviso: 'Malha viaria real exigida, mas indisponivel: OSMnx falhou | Alagamento nao avaliado' }));
  assert.ok(indisp.includes('Analise de rota indisponivel (ver aviso)') && indisp.includes('sem malha'));
  assert.ok(indisp.includes('OSMnx falhou<br>Alagamento nao avaliado'));
  assert.ok(indisp.includes('Sem alerta: analise indisponivel'));

  assert.ok(ui.renderizarBlocoRotas(ok({ fonte_malha: 'osmnx', alagamento: ALAG, isolamento: ISO_BASE() }, { geradoEm: AGORA - 31 * 60000 }), { regionId: 'r', agora: AGORA }).includes('mais de 30 min'));
  assert.ok(!semCorte.includes('mais de 30 min'));

  const mal = '<img src=x onerror=alert(1)>';
  h = render(ok({ fonte_malha: 'osmnx', alagamento: Object.assign({}, ALAG, { confianca: mal }), aviso: `<script>alert(1)</script> | ${mal}`,
    isolamento: ISO_BASE({ horizonte_isolamento_horas: 12, motivos_isolamento: [mal] }),
    alerta_hiperlocal: { mensagem_detalhada: `A rota pela ${mal} deve ser cortada`, mensagem_sms: `Rota pela ${mal}` } }));
  assert.ok(!/<img|<script/i.test(h), 'nenhuma tag injetada pelo conteudo do OSM pode sair crua');
  assert.ok(h.includes('&lt;img src=x onerror=alert(1)&gt;'));

  const ISOS = [null, ISO_BASE(), ISO_BASE({ horizonte_isolamento_horas: 0 }), ISO_BASE({ malha_desconexa: true }), ISO_BASE({ usando_grafo_sintetico: true })];
  for (const iso of ISOS) for (const alag of [{}, { executada: true, completa: false }, ALAG]) for (const al of [null, { mensagem_detalhada: 'x' }]) {
    const t = render(ok({ fonte_malha: 'osmnx', isolamento: iso, alagamento: alag, alerta_hiperlocal: al })).toLowerCase();
    assert.ok(!t.includes('permanece viavel') && !t.includes('rota livre') && !t.includes('sem risco'), 'frase de garantia proibida');
  }

  const resposta = (corpo, okStatus = true, status = 200) => ({ ok: okStatus, status, json: () => Promise.resolve(corpo) });
  const eventos = [];
  let chamadas = 0, ultimoUrl = null;
  const g = ui.criarGerenciador({
    fetchFn: (url) => { chamadas++; ultimoUrl = url; return new Promise((r) => setTimeout(() => r(resposta({ region_id: 'a/b', aviso: null })), 5)); },
    aoMudar: (id) => eventos.push(g.obter(id).fase), agora: () => AGORA,
  });
  assert.strictEqual(g.obter('a/b').fase, 'ocioso');
  const p1 = g.analisar('a/b'), p2 = g.analisar('a/b');
  assert.strictEqual(p1, p2, 'chamadas simultaneas compartilham a mesma requisicao');
  await p1;
  assert.strictEqual(chamadas, 1);
  assert.strictEqual(ultimoUrl, '/risk/a%2Fb/hyperlocal', 'id da regiao codificado na URL');
  assert.deepStrictEqual(eventos, ['carregando', 'ok']);
  assert.strictEqual(g.obter('a/b').geradoEm, AGORA);
  await g.analisar('a/b');
  assert.strictEqual(chamadas, 1, 'resultado em cache nao refaz a requisicao');
  await g.analisar('a/b', true);
  assert.strictEqual(chamadas, 2, 'forcar refaz');

  const gErro = ui.criarGerenciador({ fetchFn: () => Promise.resolve(resposta({ detail: 'Fonte de dados meteorologicos indisponivel.' }, false, 503)) });
  await gErro.analisar('r');
  assert.strictEqual(gErro.obter('r').fase, 'erro');
  assert.strictEqual(gErro.obter('r').erro, 'Fonte de dados meteorologicos indisponivel.');
  const gHtml = ui.criarGerenciador({ fetchFn: () => Promise.resolve({ ok: false, status: 502, json: () => Promise.reject(new Error('nao e json')) }) });
  await gHtml.analisar('r');
  assert.strictEqual(gHtml.obter('r').erro, 'HTTP 502');
  const gRede = ui.criarGerenciador({ fetchFn: () => Promise.reject(new Error('Failed to fetch')) });
  await gRede.analisar('r');
  assert.strictEqual(gRede.obter('r').erro, 'Failed to fetch');
  let falha = true;
  const gRetry = ui.criarGerenciador({ fetchFn: () => (falha ? Promise.reject(new Error('x')) : Promise.resolve(resposta({ region_id: 'r' }))) });
  await gRetry.analisar('r'); falha = false; await gRetry.analisar('r');
  assert.strictEqual(gRetry.obter('r').fase, 'ok');
  const gTimeout = ui.criarGerenciador({ timeoutMs: 20, fetchFn: (u, o) => new Promise((_, rej) => o.signal.addEventListener('abort', () => { const e = new Error('abortado'); e.name = 'AbortError'; rej(e); })) });
  await gTimeout.analisar('r');
  assert.ok(gTimeout.obter('r').erro.includes('excedeu') && gTimeout.obter('r').erro.includes('Tente novamente'));
  console.log('ok');
})().catch((e) => { console.error(e); process.exit(1); });
