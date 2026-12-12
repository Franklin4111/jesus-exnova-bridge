// ==UserScript==
// @name         NEXUS · enviar SSID demo a mi app
// @namespace    nexus-ai
// @version      1.0
// @description  Cuando PocketOption (cuenta DEMO) se conecta, manda el SSID a tu app NEXUS para que se reconecte sola.
// @match        https://pocketoption.com/*
// @match        https://*.pocketoption.com/*
// @run-at       document-start
// @grant        GM_xmlhttpRequest
// @grant        unsafeWindow
// @grant        exportFunction
// @connect      jesus-exnova-bridge-production.up.railway.app
// ==/UserScript==

(function () {
  'use strict';
  // === CAMBIA SOLO ESTO ===
  const APP = 'https://jesus-exnova-bridge-production.up.railway.app';
  const APP_PASSWORD = 'PON_AQUI_TU_APP_PASSWORD';
  // ========================

  const W = typeof unsafeWindow !== 'undefined' ? unsafeWindow : window;
  const proto = W.WebSocket.prototype;
  const orig = proto.send;
  let last = '';

  const hook = function (data) {
    try {
      if (typeof data === 'string' && data.startsWith('42["auth"') && data !== last && data.includes('"isDemo":1')) {
        last = data;
        GM_xmlhttpRequest({
          method: 'POST',
          url: APP + '/api/ssid-push',
          headers: { 'Content-Type': 'application/json' },
          data: JSON.stringify({ password: APP_PASSWORD, ssid: data }),
          onload: (r) => console.log('[NEXUS] SSID enviado, estado', r.status),
          onerror: () => console.log('[NEXUS] no pude contactar tu app'),
        });
      }
    } catch (e) { /* nunca romper la página */ }
    return orig.apply(this, arguments);
  };
  proto.send = typeof exportFunction === 'function' ? exportFunction(hook, W) : hook;
})();
