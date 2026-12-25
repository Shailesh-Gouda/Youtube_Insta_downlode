(() => {
  const root = document.documentElement;
  try { root.dataset.theme = localStorage.getItem('theme') || 'dark'; } catch { root.dataset.theme = 'dark'; }
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.theme')) return;
    root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light';
    try { localStorage.setItem('theme', root.dataset.theme); } catch {}
  });
})();
