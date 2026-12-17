/*
 * sw.js — service worker do Dead-Network Resilience Protocol.
 *
 * Mantem o painel carregavel e com os ultimos dados conhecidos quando a rede
 * cai. Estrategias por tipo de requisicao (ver `classificar`):
 *
 *   rede-somente        /health e /risk/.../offline-bundle, alem de tiles do
 *                       mapa e qualquer outra origem. O service worker NAO
 *                       intercepta: a falha de rede precisa chegar intacta ao
 *                       codigo da pagina. Em especial, /health NUNCA pode vir
 *                       do cache — e o heartbeat que detecta a queda; se fosse
 *                       servido do cache, o modo offline jamais ativaria.
 *   rede-primeiro-api   GETs de dados (/regions, /risk/current, /alerts/...):
 *                       tenta a rede e guarda a resposta; sem rede, devolve a
 *                       ultima copia. O painel abre com os ultimos dados.
 *   rede-primeiro-shell HTML/JS proprios: rede primeiro (deploy novo aparece
 *                       sem esperar), cache como reserva offline.
 *   cache-primeiro      Bibliotecas de CDN (Leaflet, fontes): imutaveis por
 *                       versao, entao o cache vence.
 *
 * Limitacao conhecida: tiles do mapa nao sao guardados offline (o mapa
 * aparece sem fundo); o painel de risco offline (offline-ui.js) nao depende
 * dele.
 */
'use strict';

var VERSAO = 'aigis-v2';
var CACHE_SHELL = VERSAO + '-shell';
var CACHE_API = VERSAO + '-api';
var CACHE_CDN = VERSAO + '-cdn';

var SHELL = ['/', '/offline-engine.js', '/offline-ui.js', '/rotas-ui.js'];
var CDN = [
  'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css',
  'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js',
  'https://unpkg.com/leaflet.heat@0.2.0/dist/leaflet-heat.js',
  'https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap'
];
var CDN_HOSTS = ['cdnjs.cloudflare.com', 'unpkg.com', 'fonts.googleapis.com', 'fonts.gstatic.com'];
var API_COM_FALLBACK = ['/regions', '/risk/current', '/config'];

function classificar(urlTexto, origemPropria) {
  var u = new URL(urlTexto);
  if (u.origin === origemPropria) {
    if (u.pathname === '/health' || u.pathname === '/ws' || /\/offline-bundle$/.test(u.pathname)) {
      return 'rede-somente';
    }
    if (API_COM_FALLBACK.indexOf(u.pathname) !== -1 ||
        u.pathname.indexOf('/alerts/') === 0 ||
        u.pathname.indexOf('/risk-history/') === 0) {
      return 'rede-primeiro-api';
    }
    // Demais rotas de /risk/..., /monitor/..., /geocode: calculo ao vivo ou acao — nunca do cache.
    if (u.pathname.indexOf('/risk/') === 0 || u.pathname.indexOf('/monitor/') === 0 ||
        u.pathname.indexOf('/geocode') === 0) {
      return 'rede-somente';
    }
    return 'rede-primeiro-shell';
  }
  if (CDN_HOSTS.indexOf(u.hostname) !== -1) return 'cache-primeiro';
  return 'rede-somente';
}

function precache() {
  return caches.open(CACHE_SHELL).then(function (shell) {
    return shell.addAll(SHELL); // essencial: se falhar, a instalacao falha e tenta de novo depois
  }).then(function () {
    return caches.open(CACHE_CDN);
  }).then(function (cdn) {
    // Melhor esforco: uma CDN fora do ar nao pode impedir a instalacao.
    return Promise.all(CDN.map(function (url) {
      return cdn.add(new Request(url, { mode: 'no-cors' })).catch(function () {});
    }));
  });
}

function redePrimeiro(req, nomeCache) {
  return caches.open(nomeCache).then(function (cache) {
    return fetch(req).then(function (resp) {
      if (resp && resp.ok) cache.put(req, resp.clone());
      return resp;
    }).catch(function (erro) {
      return cache.match(req).then(function (emCache) {
        if (emCache) return emCache;
        if (req.mode === 'navigate') {
          return cache.match('/').then(function (raiz) { if (raiz) return raiz; throw erro; });
        }
        throw erro;
      });
    });
  });
}

function cachePrimeiro(req) {
  return caches.open(CACHE_CDN).then(function (cache) {
    return cache.match(req).then(function (emCache) {
      if (emCache) return emCache;
      return fetch(req).then(function (resp) {
        // Respostas opacas (no-cors, type 'opaque') tem ok=false mas sao cacheaveis.
        if (resp && (resp.ok || resp.type === 'opaque')) cache.put(req, resp.clone());
        return resp;
      });
    });
  });
}

self.addEventListener('install', function (evento) {
  evento.waitUntil(precache().then(function () { return self.skipWaiting(); }));
});

self.addEventListener('activate', function (evento) {
  evento.waitUntil(
    caches.keys().then(function (nomes) {
      return Promise.all(nomes.filter(function (n) { return n.indexOf(VERSAO) !== 0; })
        .map(function (n) { return caches.delete(n); }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (evento) {
  var req = evento.request;
  if (req.method !== 'GET') return;
  var modo = classificar(req.url, self.location.origin);
  if (modo === 'rede-somente') return; // nao intercepta: a falha de rede chega intacta a pagina
  if (modo === 'rede-primeiro-api') evento.respondWith(redePrimeiro(req, CACHE_API));
  else if (modo === 'rede-primeiro-shell') evento.respondWith(redePrimeiro(req, CACHE_SHELL));
  else if (modo === 'cache-primeiro') evento.respondWith(cachePrimeiro(req));
});
