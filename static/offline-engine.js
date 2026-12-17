/*
 * offline-engine.js — motor de risco do modo desconectado (navegador).
 *
 * Implementa EXATAMENTE a mesma logica de aigis/offline_engine.py
 * (estimar_risco_offline): interpolacao linear entre os checkpoints de risco
 * ja calculados pelo servidor, piso de seguranca por intensidade de chuva/
 * vento, e contagem regressiva ate o isolamento da rota — tudo apenas com o
 * relogio do dispositivo, sem nenhuma chamada de rede.
 *
 * As duas implementacoes sao validadas contra os mesmos vetores de teste
 * (tests/fixtures/offline_vectors.json), cujos valores esperados foram
 * calculados a mao. Ao alterar a logica aqui, altere tambem o Python (e
 * vice-versa); os testes falham se as duas divergirem.
 *
 * Este arquivo NAO depende de Leaflet, DOM nem rede: precisa continuar
 * funcionando mesmo quando todo o resto da pagina falhou ao carregar.
 */
(function (raiz, fabrica) {
  if (typeof module === 'object' && module.exports) {
    module.exports = fabrica();
  } else {
    raiz.AIGIS_OFFLINE_ENGINE = fabrica();
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var NIVEL_POR_ORDEM = ['BAIXO', 'MODERADO', 'ALTO', 'CRITICO'];
  var ORDEM_NIVEL = { BAIXO: 0, MODERADO: 1, ALTO: 2, CRITICO: 3 };

  function r1(v) { return Math.round(v * 10) / 10; }
  function r2(v) { return Math.round(v * 100) / 100; }

  function classificar(escore, lim) {
    if (escore <= lim.baixo_max) return 'BAIXO';
    if (escore <= lim.moderado_max) return 'MODERADO';
    if (escore <= lim.alto_max) return 'ALTO';
    return 'CRITICO';
  }

  // Interpolacao linear por partes; fora do intervalo segura o extremo (nunca extrapola).
  function interpolar(checkpoints, horas, ler) {
    if (horas <= checkpoints[0].h) return ler(checkpoints[0]);
    for (var i = 0; i < checkpoints.length - 1; i++) {
      var anterior = checkpoints[i];
      var proximo = checkpoints[i + 1];
      if (horas <= proximo.h) {
        var span = proximo.h - anterior.h;
        var fracao = span > 0 ? (horas - anterior.h) / span : 0;
        return ler(anterior) + (ler(proximo) - ler(anterior)) * fracao;
      }
    }
    return ler(checkpoints[checkpoints.length - 1]);
  }

  function estimarRiscoOffline(bundle, agora) {
    var lim = bundle.limiares;
    var checkpoints = bundle.checkpoints.slice().sort(function (a, b) { return a.h - b.h; });
    var geradoMs = Date.parse(bundle.gerado_em);
    var agoraMs = agora instanceof Date ? agora.getTime() : (typeof agora === 'number' ? agora : Date.parse(agora));

    var decorridoBruto = (agoraMs - geradoMs) / 3600000;
    var relogioInconsistente = decorridoBruto < 0; // relogio do dispositivo atras da geracao do bundle
    var decorrido = Math.max(0, decorridoBruto);
    var expirado = decorrido > checkpoints[checkpoints.length - 1].h;

    var escore = interpolar(checkpoints, decorrido, function (c) { return c.escore_composto; });
    var ameacas = {};
    Object.keys(checkpoints[0].ameacas).forEach(function (tipo) {
      ameacas[tipo] = r1(interpolar(checkpoints, decorrido, function (c) {
        return c.ameacas[tipo] !== undefined ? c.ameacas[tipo] : 0;
      }));
    });
    var nivelCalculado = classificar(escore, lim);

    // Intensidade da hora corrente: ponto da curva com t <= agora < t + 1h.
    var intensidade = null;
    var curva = bundle.curva_horaria || [];
    for (var i = 0; i < curva.length; i++) {
      var inicio = Date.parse(curva[i].t);
      if (inicio <= agoraMs && agoraMs < inicio + 3600000) {
        intensidade = {
          precip_mm_h: curva[i].precip_mm === undefined ? null : curva[i].precip_mm,
          vento_kmh: curva[i].vento_kmh === undefined ? null : curva[i].vento_kmh
        };
        break;
      }
    }

    var piso = 'BAIXO';
    if (intensidade !== null) {
      var chuva = intensidade.precip_mm_h;
      var vento = intensidade.vento_kmh;
      if ((chuva !== null && chuva >= lim.chuva_muito_forte_mm_h) ||
          (vento !== null && vento >= lim.rajada_muito_forte_kmh)) {
        piso = 'ALTO';
      } else if ((chuva !== null && chuva >= lim.chuva_forte_mm_h) ||
                 (vento !== null && vento >= lim.rajada_forte_kmh)) {
        piso = 'MODERADO';
      }
    }
    var nivel = NIVEL_POR_ORDEM[Math.max(ORDEM_NIVEL[nivelCalculado], ORDEM_NIVEL[piso])];
    var pisoAplicado = ORDEM_NIVEL[piso] > ORDEM_NIVEL[nivelCalculado];

    var isolamento = null;
    var hIso = bundle.isolamento_horas;
    if (hIso !== null && hIso !== undefined) {
      var prazoMs = geradoMs + hIso * 3600000;
      var restante = (prazoMs - agoraMs) / 3600000;
      isolamento = {
        horizonte_h: hIso,
        prazo: new Date(prazoMs).toISOString(),
        restante_h: r2(restante),
        encerrada: restante < 0
      };
    }

    var janelaIsoCritica = isolamento !== null &&
      isolamento.restante_h >= 0 && isolamento.restante_h <= lim.isolamento_alerta_horas;
    var alerta = nivel === 'ALTO' || nivel === 'CRITICO' || janelaIsoCritica;

    return {
      decorrido_h: r2(decorrido),
      expirado: expirado,
      relogio_inconsistente: relogioInconsistente,
      escore_composto: r1(escore),
      nivel_calculado: nivelCalculado,
      nivel: nivel,
      piso_aplicado: pisoAplicado,
      ameacas: ameacas,
      intensidade: intensidade,
      isolamento: isolamento,
      alerta: alerta,
      fidelidade: 'reduzida'
    };
  }

  return { estimarRiscoOffline: estimarRiscoOffline };
});
