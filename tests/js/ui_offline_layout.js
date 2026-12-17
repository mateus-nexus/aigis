// Garantias de LAYOUT da interface offline (static/offline-ui.js) com um DOM simulado.
// Nao ha motor de layout em Node, entao nao se mede pixel: testam-se as INVARIANTES que impedem a
// sobreposicao ao cabecalho (onde o controle e montado, quais regras CSS ele usa, onde o painel fica).
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const RAIZ = path.join(__dirname, '..', '..');

class FakeEl {
  constructor(tag) { this.tagName = tag; this.children = []; this.parent = null; this.id = ''; this.className = '';
    this._texto = ''; this.style = {}; this.attrs = {}; this.listeners = {}; this.disabled = false; this.type = ''; }
  get classList() {
    const self = this; const toks = () => self.className.split(/\s+/).filter(Boolean);
    return { add: (c) => { if (!toks().includes(c)) self.className = [...toks(), c].join(' '); },
             remove: (c) => { self.className = toks().filter((t) => t !== c).join(' '); },
             contains: (c) => toks().includes(c) };
  }
  set textContent(v) { this._texto = String(v); this.children = []; }
  get textContent() { return this._texto + this.children.map((c) => c.textContent).join(''); }
  appendChild(c) { if (c.parent) c.parent.children = c.parent.children.filter((x) => x !== c); c.parent = this; this.children.push(c); return c; }
  replaceChildren(...nos) { this.children.forEach((c) => { c.parent = null; }); this.children = []; this._texto = ''; nos.forEach((n) => this.appendChild(n)); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  contains(n) { for (let x = n; x; x = x.parent) { if (x === this) return true; } return false; }
  getBoundingClientRect() { return this.rect || { bottom: 0 }; }
}

function criarPagina({ comSlot = true, alturaCabecalho = 72 } = {}) {
  const doc = {
    head: new FakeEl('head'), body: new FakeEl('body'), listeners: {}, cabecalho: null,
    createElement: (t) => new FakeEl(t),
    getElementById(id) { const busca = (n) => { if (n.id === id) return n; for (const c of n.children) { const r = busca(c); if (r) return r; } return null; }; return busca(this.body); },
    querySelector(sel) { return sel === 'header' ? this.cabecalho : null; },
    addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); },
  };
  let slot = null;
  if (alturaCabecalho !== null) {
    const cab = new FakeEl('header'); cab.rect = { bottom: alturaCabecalho }; doc.body.appendChild(cab); doc.cabecalho = cab;
    if (comSlot) { slot = new FakeEl('span'); slot.id = 'aigis-offline-slot'; cab.appendChild(slot); }
  }
  const dados = {};
  const localStorage = { setItem: (k, v) => { dados[k] = String(v); }, getItem: (k) => (k in dados ? dados[k] : null),
    key: (i) => Object.keys(dados)[i] || null, get length() { return Object.keys(dados).length; } };
  const sandbox = { document: doc, localStorage, navigator: {}, setInterval, clearInterval, setTimeout, clearTimeout, console, AbortController,
                    AIGIS_OFFLINE_SEM_AUTOINIT: true };
  sandbox.self = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(RAIZ, 'static', 'offline-engine.js'), 'utf-8'), sandbox);
  vm.runInContext(fs.readFileSync(path.join(RAIZ, 'static', 'offline-ui.js'), 'utf-8'), sandbox);
  return { doc, slot, ui: sandbox.AIGIS_OFFLINE, cabecalho: doc.cabecalho };
}

const clicar = (doc, el) => { const ev = { target: el }; for (let n = el; n; n = n.parent) (n.listeners.click || []).forEach((f) => f(ev)); (doc.listeners.click || []).forEach((f) => f(ev)); };
const tecla = (doc, key) => (doc.listeners.keydown || []).forEach((f) => f({ key }));
const BUNDLE = JSON.parse(fs.readFileSync(path.join(RAIZ, 'tests', 'fixtures', 'offline_vectors.json'), 'utf-8')).bundles.base;

// ---- 1) com slot: o controle vive NO cabecalho, em fluxo normal, e nao flutua ----
let { doc, slot, ui } = criarPagina();
const e = ui.montarInterface();
assert.strictEqual(slot.children[0], e.chip, 'o botao e montado dentro do slot do cabecalho');
assert.ok(!doc.body.children.includes(e.chip), 'e nao e filho direto do body');
assert.ok(!e.chip.classList.contains('flutuante'));
const css = doc.head.children[0].textContent;
const regraRaiz = css.match(/#aigis-off-chip\{([^}]*)\}/)[1];
assert.ok(regraRaiz.includes('position:relative') && !/fixed|absolute/.test(regraRaiz), 'a raiz do controle nao e fixa nem absoluta: ocupa espaco no fluxo do cabecalho');

// ---- 2) o modo flutuante (sem slot) nunca ancora no topo, onde fica o cabecalho ----
const regraFlut = css.match(/#aigis-off-chip\.flutuante\{([^}]*)\}/)[1];
assert.ok(regraFlut.includes('bottom:') && !/(^|;)top:/.test(regraFlut), 'fallback fica embaixo e nunca no topo');
({ doc, ui } = criarPagina({ comSlot: false }));
const f = ui.montarInterface();
assert.ok(doc.body.children.includes(f.chip) && f.chip.classList.contains('flutuante'), 'sem slot: cai no body, no modo flutuante');
assert.ok(/#aigis-off-chip\.flutuante #aigis-off-menu\{top:auto;bottom:/.test(doc.head.children[0].textContent), 'no fallback o menu abre para cima');

// ---- 3) o botao e compacto; o menu abre sob demanda e fecha direito ----
({ doc, slot, ui } = criarPagina());
const u = ui.montarInterface();
ui.atualizarChip();
assert.strictEqual(u.gatilho.textContent, 'Modo offline (sem cache)');
assert.ok(u.gatilho.textContent.length <= 30, 'rotulo compacto');
assert.ok(!u.menu.classList.contains('aberto'), 'menu comeca fechado: nao cobre nada ate o usuario pedir');
assert.strictEqual(u.gatilho.getAttribute('aria-expanded'), 'false');
clicar(doc, u.gatilho);
assert.ok(u.menu.classList.contains('aberto') && u.gatilho.getAttribute('aria-expanded') === 'true', 'clicar abre');
clicar(doc, u.menu.children[0]);
assert.ok(u.menu.classList.contains('aberto'), 'clicar dentro do menu nao fecha');
clicar(doc, u.gatilho);
assert.ok(!u.menu.classList.contains('aberto'), 'clicar no botao de novo fecha');
clicar(doc, u.gatilho); clicar(doc, doc.cabecalho);
assert.ok(!u.menu.classList.contains('aberto'), 'clicar fora fecha');
clicar(doc, u.gatilho); tecla(doc, 'Escape');
assert.ok(!u.menu.classList.contains('aberto'), 'Escape fecha');
// conteudo do menu: as tres coisas que antes eram botoes soltos na barra
const textos = u.menu.children.map((c) => c.textContent);
assert.ok(textos.some((t) => t.includes('Conexao: ativa')) && textos.includes('Ativar alertas sonoros') && textos.some((t) => t.startsWith('Preparar offline')));
clicar(doc, u.menu.children[1]);  // "Ativar alertas sonoros": sem AudioContext no ambiente, avisa em vez de falhar calado
assert.strictEqual(u.menu.children[1].textContent, 'Som indisponivel neste navegador');

// ---- 4) o rotulo reflete cache e estado de conexao ----
ui.salvarBundle({ region_id: 'a' }); ui.salvarBundle({ region_id: 'b' });
ui.atualizarChip();
assert.strictEqual(u.gatilho.textContent, 'Modo offline (2 em cache)');
ui._estado.offline = true; ui.atualizarChip();
assert.strictEqual(u.gatilho.textContent, 'MODO OFFLINE');
assert.ok(u.gatilho.classList.contains('offline'), 'offline fica destacado no proprio botao, sem abrir o menu');
assert.ok(u.resumo.textContent.includes('PERDIDA'));

// ---- 5) o painel de risco offline fica ABAIXO do cabecalho, pela altura real dele ----
({ doc, ui } = criarPagina({ alturaCabecalho: 72 }));
ui._estado.offline = true; ui._estado.regiaoAtiva = 'x';
ui.recalcular();  // sem bundle: painel "sem dados em cache"
let painel = ui.montarInterface().painel;
assert.strictEqual(painel.style.display, 'block');
assert.strictEqual(painel.style.top, '80px', 'logo abaixo de um cabecalho de 72 px, com 8 px de folga');
doc.cabecalho.rect = { bottom: 130 };  // cabecalho cresceu (tela estreita, quebra de linha)
ui.recalcular();
assert.strictEqual(painel.style.top, '138px', 'acompanha o cabecalho se ele mudar de altura');
ui.salvarBundle(BUNDLE); ui._estado.regiaoAtiva = BUNDLE.region_id;
ui.recalcular();  // caminho com bundle (renderizarPainel)
assert.strictEqual(painel.style.top, '138px', 'o caminho com dados tambem respeita o cabecalho');
assert.ok(painel.textContent.includes('MODO OFFLINE'));
({ ui } = criarPagina({ alturaCabecalho: null }));
assert.strictEqual(ui.topoAbaixoDoCabecalho(), 8, 'sem cabecalho na pagina: so a folga minima');
console.log('ok');
