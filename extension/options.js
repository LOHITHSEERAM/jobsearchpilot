const token = document.getElementById('token'), server = document.getElementById('server'), msg = document.getElementById('msg');
chrome.storage.local.get(['token', 'server'], s => { token.value = s.token || ''; server.value = s.server || ''; });
document.getElementById('save').onclick = () => chrome.storage.local.set({token: token.value.trim(), server: server.value.trim()}, () => {
  chrome.runtime.sendMessage({type: 'health'}, r => { msg.textContent = r && r.ok ? 'Saved. Connected.' : 'Saved, but: ' + ((r && r.error) || 'not reachable'); });
});
