const s = document.getElementById('s');
chrome.runtime.sendMessage({type: 'health'}, r => {
  s.textContent = r && r.ok ? 'Connected to your pilot.' : 'Not connected: ' + ((r && r.error) || 'start `uv run pilot serve`');
});
document.getElementById('fill').onclick = () => chrome.runtime.sendMessage({type: 'fill-active'}, () => window.close());
document.getElementById('opts').onclick = e => { e.preventDefault(); chrome.runtime.openOptionsPage(); };
