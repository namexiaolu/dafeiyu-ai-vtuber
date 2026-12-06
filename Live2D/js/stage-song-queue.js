(() => {
  const panel = document.getElementById('stage-song-queue');
  let previous = '';

  function row(tag, song, label) {
    const item = document.createElement(tag);
    const status = document.createElement('span');
    status.className = 'song-status';
    status.textContent = label;
    const title = document.createElement('strong');
    title.textContent = song.title;
    const viewer = document.createElement('span');
    viewer.className = 'song-viewer';
    viewer.textContent = song.requested_by || '';
    item.append(status, title, viewer);
    return item;
  }

  function render(state) {
    const next = (state.upcoming || []).slice(0, 3);
    panel.replaceChildren();
    panel.hidden = !state.current && next.length === 0;
    if (state.current) panel.append(row('p', state.current, '正在播放'));
    if (next.length) {
      const list = document.createElement('ol');
      list.setAttribute('aria-label', '待播放');
      list.append(...next.map((song, index) => row('li', song, index === 0 ? '下一首' : '候播')));
      panel.append(list);
    }
  }

  async function poll() {
    try {
      const response = await fetch('http://127.0.0.1:8082/song_queue', {
        cache: 'no-store', signal: AbortSignal.timeout(900),
      });
      if (!response.ok) throw new Error('song queue unavailable');
      const state = await response.json();
      const key = JSON.stringify(state);
      if (key !== previous) {
        render(state);
        previous = key;
      }
    } catch {
      panel.hidden = true;
      previous = '';
    }
    setTimeout(poll, 1000);
  }

  poll();
})();
