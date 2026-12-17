// Executa os vetores compartilhados contra static/offline-engine.js e imprime
// {nome_do_caso: resultado} em JSON. A comparacao com os valores esperados
// (calculados a mao) e feita em tests/test_offline_engine_js.py.
const path = require('path');
const fs = require('fs');
const motor = require(path.join(__dirname, '..', '..', 'static', 'offline-engine.js'));
const vetores = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'offline_vectors.json'), 'utf-8'));
const saida = {};
for (const caso of vetores.casos) {
  saida[caso.nome] = motor.estimarRiscoOffline(vetores.bundles[caso.bundle], new Date(caso.agora));
}
process.stdout.write(JSON.stringify(saida));
