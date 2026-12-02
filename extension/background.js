// Talks to the local pilot server. Only this service worker holds the token,
// and only it can reach 127.0.0.1 (host_permissions): pages never see either.
const DEFAULT_SERVER = 'http://127.0.0.1:8765';

async function settings() {
  const s = await chrome.storage.local.get(['token', 'server']);
  return {token: s.token || '', server: (s.server || DEFAULT_SERVER).replace(/\/$/, '')};
}

async function api(path, options = {}) {
  const {token, server} = await settings();
  return fetch(server + path, {...options, headers: {...(options.headers || {}), 'X-Pilot-Token': token}});
}

function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  (async () => {
    try {
      if (msg.type === 'plan') {
        const res = await api('/api/plan', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                            body: JSON.stringify({url: msg.url, fields: msg.fields})});
        const data = await res.json().catch(() => ({}));
        reply(res.ok ? {ok: true, ...data} : {ok: false, error: data.error || `HTTP ${res.status}`});
      } else if (msg.type === 'resume') {
        if (!/^\/api\/resume\?job=[\w-]+$/.test(msg.path || '')) return reply({ok: false, error: 'bad path'});
        const res = await api(msg.path);
        if (!res.ok) return reply({ok: false, error: `HTTP ${res.status}`});
        reply({ok: true, base64: toBase64(await res.arrayBuffer())});
      } else if (msg.type === 'health') {
        const res = await api('/api/health');
        const data = await res.json().catch(() => ({}));
        reply({ok: res.ok, error: data.error});
      } else if (msg.type === 'fill-active') {
        const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
        await chrome.scripting.executeScript({target: {tabId: tab.id, allFrames: true}, files: ['content.js']});
        await chrome.tabs.sendMessage(tab.id, {type: 'fill'});
        reply({ok: true});
      } else {
        reply({ok: false, error: 'unknown message'});
      }
    } catch (error) {
      reply({ok: false, error: String(error && error.message || error)});
    }
  })();
  return true;
});
