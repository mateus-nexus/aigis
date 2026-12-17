// Testa as partes puras de static/offline-ui.js carregando-o em um contexto vm
// que imita o navegador (self + localStorage simulado, sem document).
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const assert = require('assert');

function carregar(localStorage) {
  const sandbox = { localStorage, setInterval, clearInterval, setTimeout, clearTimeout, console, AbortController, fetch: undefined };
  sandbox.self = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', '..', 'static', 'offline-ui.js'), 'utf-8'), sandbox);
  return sandbox.AIGIS_OFFLINE;
}

function armazenamentoFalso() {
  const dados = {};
  return {
    setItem: (k, v) => { dados[k] = String(v); },
    getItem: (k) => (k in dados ? dados[k] : null),
    key: (i) => Object.keys(dados)[i] || null,
    get length() { return Object.keys(dados).length; },
    _dados: dados,
  };
}

const ui = carregar(armazenamentoFalso());

// --- decidirAlertaSonoro: borda de subida, subida de nivel, repeticao ---
const A = (nivel, alerta) => ({ nivel, alerta });
assert.strictEqual(ui.decidirAlertaSonoro(null, A('ALTO', true), 0, 1000), true, 'primeira estimativa em alerta toca');
assert.strictEqual(ui.decidirAlertaSonoro(A('BAIXO', false), A('ALTO', true), 0, 1000), true, 'borda de subida toca');
assert.strictEqual(ui.decidirAlertaSonoro(A('ALTO', true), A('ALTO', true), 1000, 2000), false, 'mesmo nivel logo apos o som nao repete');
assert.strictEqual(ui.decidirAlertaSonoro(A('ALTO', true), A('ALTO', true), 0, 130000), true, 'repete apos 120 s');
assert.strictEqual(ui.decidirAlertaSonoro(A('ALTO', true), A('CRITICO', true), 1000, 2000), true, 'subida de nivel toca na hora');
assert.strictEqual(ui.decidirAlertaSonoro(A('ALTO', true), A('BAIXO', false), 0, 999999), false, 'sem alerta nunca toca');
assert.strictEqual(ui.decidirAlertaSonoro(A('ALTO', true), A('MODERADO', true), 0, 5000), false, 'descida de nivel nao toca de novo');

// --- formatacao ---
assert.strictEqual(ui.formatarIdade(0.5), 'ha 30 min');
assert.strictEqual(ui.formatarIdade(0.01), 'ha 1 min');
assert.strictEqual(ui.formatarIdade(3.24), 'ha 3,2 h');
assert.strictEqual(ui.formatarContagem(4), 'faltam 4 h 00 min');
assert.strictEqual(ui.formatarContagem(1.5), 'faltam 1 h 30 min');
assert.strictEqual(ui.formatarContagem(0.999), 'faltam 1 h 00 min', 'minutos arredondam para 60 -> vira +1 h');
assert.strictEqual(ui.formatarContagem(-1), 'janela de evacuacao encerrada');

// --- armazenamento ---
const bundle = { region_id: 'r1', region_nome: 'Regiao 1', gerado_em: '2026-10-08T12:00:00+00:00' };
assert.strictEqual(ui.salvarBundle(bundle), true);
// Objetos do contexto vm tem outro Object.prototype: compara-se o conteudo serializado.
assert.strictEqual(JSON.stringify(ui.lerBundle('r1')), JSON.stringify(bundle), 'round-trip do bundle');
assert.strictEqual(ui.lerBundle('inexistente'), null);
ui.salvarBundle({ region_id: 'r2' });
assert.strictEqual(JSON.stringify(ui.regioesEmCache().sort()), JSON.stringify(['r1', 'r2']));

const lsCorrompido = armazenamentoFalso();
lsCorrompido.setItem('aigis.offline.bundle.x', '{json quebrado');
assert.strictEqual(carregar(lsCorrompido).lerBundle('x'), null, 'JSON corrompido vira null, nao excecao');

const lsCheio = { setItem() { throw new Error('QuotaExceededError'); }, getItem: () => null, key: () => null, length: 0 };
assert.strictEqual(carregar(lsCheio).salvarBundle(bundle), false, 'cota cheia vira false, nao excecao');

// --- histerese de conexao ---
const ui2 = carregar(armazenamentoFalso());
const st = ui2._estado;
ui2.atualizarConexao(false, false, false);
assert.strictEqual(st.offline, false, 'uma unica falha nao declara offline');
ui2.atualizarConexao(false, false, false);
assert.strictEqual(st.offline, true, 'duas falhas seguidas declaram offline');
ui2.atualizarConexao(true, false, false);
assert.strictEqual(st.offline, false, 'sucesso volta a online e zera as falhas');
assert.strictEqual(st.falhas, 0);
ui2.atualizarConexao(false, true, false);
assert.strictEqual(st.offline, true, 'navegador offline declara na hora');
ui2.atualizarConexao(true, false, false);
ui2.atualizarConexao(false, false, true);
assert.strictEqual(st.offline, true, 'verificacao inicial (imediato) declara na primeira falha');
clearInterval(st.timerRecalculo);
console.log('ok');
