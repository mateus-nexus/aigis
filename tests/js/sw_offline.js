// Testa static/sw.js em um contexto vm com caches/fetch/Request simulados.
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const ORIGEM = 'http://localhost:8000';
const CDN_LEAFLET = 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js';

function montar() {
  const estado = { online: true, falhas: new Set(), skip: false, claimed: false };
  const store = new Map();
  const ouvintes = {};
  const resolverUrl = (x) => (typeof x === 'string' ? new URL(x, ORIGEM).href : x.url);

  const fetchMock = (x) => {
    const url = resolverUrl(x);
    if (!estado.online || estado.falhas.has(url)) return Promise.reject(new Error('sem rede: ' + url));
    const resp = { ok: true, type: 'basic', url, corpo: 'rede:' + url };
    resp.clone = () => resp;
    return Promise.resolve(resp);
  };
  class Request {
    constructor(url, opts) { this.url = resolverUrl(url); this.method = 'GET'; this.mode = (opts && opts.mode) || 'cors'; }
  }
  const caches = {
    open(nome) {
      if (!store.has(nome)) store.set(nome, new Map());
      const m = store.get(nome);
      return Promise.resolve({
        addAll: (urls) => Promise.all(urls.map((u) => fetchMock(u).then((r) => { m.set(resolverUrl(u), r); }))),
        add: (req) => fetchMock(req).then((r) => { m.set(resolverUrl(req), r); }),
        put: (req, resp) => { m.set(resolverUrl(req), resp); return Promise.resolve(); },
        match: (req) => Promise.resolve(m.get(resolverUrl(req))),
      });
    },
    keys: () => Promise.resolve([...store.keys()]),
    delete: (nome) => { store.delete(nome); return Promise.resolve(true); },
  };
  const self = {
    location: { origin: ORIGEM },
    addEventListener: (tipo, fn) => { ouvintes[tipo] = fn; },
    skipWaiting: () => { estado.skip = true; },
    clients: { claim: () => { estado.claimed = true; } },
  };
  const sandbox = { self, caches, fetch: fetchMock, Request, URL, Promise, console };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', '..', 'static', 'sw.js'), 'utf-8'), sandbox);

  async function instalar() { const ev = { waitUntil(p) { this.p = p; } }; ouvintes.install(ev); await ev.p; }
  async function ativar() { const ev = { waitUntil(p) { this.p = p; } }; ouvintes.activate(ev); await ev.p; }
  async function requisitar(url, { metodo = 'GET', modo = 'cors' } = {}) {
    const ev = { request: { url: new URL(url, ORIGEM).href, method: metodo, mode: modo }, respondWith(p) { this.p = p; } };
    ouvintes.fetch(ev);
    return { interceptado: ev.p !== undefined, promessa: ev.p };
  }
  return { estado, store, instalar, ativar, requisitar };
}

(async () => {
  // --- instalacao: shell essencial, CDN melhor esforco ---
  let m = montar();
  m.estado.falhas.add('https://unpkg.com/leaflet.heat@0.2.0/dist/leaflet-heat.js'); // uma CDN fora do ar
  await m.instalar();
  assert.strictEqual(m.store.get('aigis-v2-shell').size, 4, 'shell precacheado (inclui rotas-ui.js)');
  assert.strictEqual(m.store.get('aigis-v2-cdn').size, 3, 'CDN: as que responderam foram guardadas, a que falhou nao derrubou a instalacao');
  assert.strictEqual(m.estado.skip, true);

  m = montar();
  m.estado.falhas.add(ORIGEM + '/offline-engine.js'); // asset ESSENCIAL falha
  await assert.rejects(m.instalar(), 'falha em asset essencial do shell deve falhar a instalacao');

  // --- ativacao: limpa caches de versoes antigas ---
  m = montar();
  await m.instalar();
  m.store.set('aigis-v0-shell', new Map());
  await m.ativar();
  assert.ok(!m.store.has('aigis-v0-shell'), 'cache de versao antiga removido');
  assert.ok(m.store.has('aigis-v2-shell'), 'cache da versao atual preservado');
  assert.strictEqual(m.estado.claimed, true);

  // --- online: dados sao buscados e guardados ---
  m = montar();
  await m.instalar();
  let r = await m.requisitar('/regions');
  assert.strictEqual(r.interceptado, true);
  const online = await r.promessa;
  assert.strictEqual(online.corpo, 'rede:' + ORIGEM + '/regions');
  await m.requisitar('/risk/current').then((x) => x.promessa);

  // --- OFFLINE ---
  m.estado.online = false;

  // dados: ultima copia
  r = await m.requisitar('/regions');
  assert.strictEqual((await r.promessa).corpo, 'rede:' + ORIGEM + '/regions', 'offline: /regions vem do cache');
  r = await m.requisitar('/risk/current');
  assert.strictEqual((await r.promessa).corpo, 'rede:' + ORIGEM + '/risk/current', 'offline: /risk/current vem do cache');

  // API nunca vista + sem rede: o erro de rede precisa chegar a pagina
  r = await m.requisitar('/alerts/active');
  await assert.rejects(r.promessa, 'sem copia e sem rede: propaga o erro, nao inventa resposta');

  // CRITICO: o heartbeat nunca pode ser servido do cache
  r = await m.requisitar('/health');
  assert.strictEqual(r.interceptado, false, '/health NAO pode ser interceptado (senao o modo offline nunca ativa)');

  // bundle offline e calculos ao vivo: nao interceptados
  for (const url of ['/risk/sao_paulo_br/offline-bundle', '/risk/trajectory', '/risk/sao_paulo_br', '/risk/sao_paulo_br/trajectory', '/geocode?consulta=x']) {
    r = await m.requisitar(url);
    assert.strictEqual(r.interceptado, false, url + ' nao deve ser interceptado');
  }

  // shell: pagina abre offline, inclusive rotas desconhecidas em navegacao
  r = await m.requisitar('/', { modo: 'navigate' });
  assert.strictEqual((await r.promessa).corpo, 'rede:' + ORIGEM + '/', 'offline: / vem do shell');
  r = await m.requisitar('/rota-que-nao-existe', { modo: 'navigate' });
  assert.strictEqual((await r.promessa).corpo, 'rede:' + ORIGEM + '/', 'offline: navegacao desconhecida cai no shell');
  r = await m.requisitar('/offline-engine.js');
  assert.strictEqual((await r.promessa).corpo, 'rede:' + ORIGEM + '/offline-engine.js', 'offline: motor offline disponivel');

  // CDN: cache vence; tiles de mapa ficam fora
  r = await m.requisitar(CDN_LEAFLET);
  assert.strictEqual((await r.promessa).corpo, 'rede:' + CDN_LEAFLET, 'offline: Leaflet vem do cache');
  r = await m.requisitar('https://server.arcgisonline.com/ArcGIS/rest/services/x/tile/1/2/3');
  assert.strictEqual(r.interceptado, false, 'tiles de mapa nao sao interceptados');

  // metodos nao-GET passam direto
  r = await m.requisitar('/monitor/run-once', { metodo: 'POST' });
  assert.strictEqual(r.interceptado, false);

  // online novamente: /health continua nao interceptado e nada dele foi guardado
  m.estado.online = true;
  r = await m.requisitar('/health');
  assert.strictEqual(r.interceptado, false);
  for (const cache of m.store.values()) {
    assert.ok(![...cache.keys()].some((k) => k.endsWith('/health')), '/health nunca pode estar em nenhum cache');
  }
  console.log('ok');
})().catch((e) => { console.error(e); process.exit(1); });
