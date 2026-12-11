(() => {
  const stage = document.getElementById('stage');
  const note = document.createElement('aside');
  note.id = 'stage-dialogue';
  note.hidden = true;
  note.setAttribute('aria-label', '近期直播对话');
  stage.append(note);

  const style = document.createElement('style');
  style.textContent = `
    #stage-dialogue{position:absolute;z-index:7;top:60px;left:96px;width:430px;
      padding:16px 20px;border:1px solid #8dcfc8;border-left:6px solid #67b9ac;
      border-radius:9px;background:#f2fffa;color:#123936;box-shadow:0 6px 22px #061b3a55;
      font:500 22px/1.35 "Microsoft YaHei",sans-serif;pointer-events:none}
    #stage[data-layout="clean-portrait"] #stage-dialogue{top:300px;left:112px;width:380px;font-size:22px}
    #stage-dialogue[hidden]{display:none}
    #stage-dialogue h2{font:700 1em/1.35 "Microsoft YaHei",sans-serif;margin:0 0 6px}
    #stage-dialogue p{margin:0;padding:7px 0;border-top:1px solid #9ccdc6;overflow-wrap:anywhere;
      display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden}
    #stage-dialogue strong{color:#176355}
  `;
  document.head.append(style);

  let previous = '';
  async function refresh() {
    try {
      const response = await fetch('/live-dialogue', {cache: 'no-store', signal: AbortSignal.timeout(2000)});
      if (!response.ok) return;
      const messages = await response.json();
      const key = messages.map(message => message.id).join(',');
      if (key === previous) return;
      previous = key;
      const heading = document.createElement('h2');
      heading.textContent = '刚刚聊过';
      note.replaceChildren(heading);
      for (const message of messages.slice(0, 3).reverse()) {
        const line = document.createElement('p');
        const name = document.createElement('strong');
        const speaker = message.kind === 'comment' ? message.name || message.viewer_id || '匿名' : '大肥鱼';
        name.textContent = `${speaker}：`;
        line.append(name, document.createTextNode(message.content));
        note.append(line);
      }
      note.hidden = !messages.length;
    } catch {
      // The stage remains available during a connection interruption.
    } finally {
      setTimeout(refresh, 2000);
    }
  }
  refresh();
})();
