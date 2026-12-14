// The original task editor still owns the controls. Only persistence and the agenda source change.
const RN = (() => {
  const data = JSON.parse(document.getElementById('local-data').textContent);
  const el = id => document.getElementById(id);
  let queue = Promise.resolve(), pending = 0, stale = false;
  function write(path, payload) {
    const body = JSON.stringify(payload);
    pending++;
    queue = queue.then(async () => {
      try {
        if (stale) throw Error('另一页已保存，请先刷新。');
        const res = await fetch(path, {method:'POST', headers:{
          'Content-Type':'application/json', 'If-Match':String(data.revision)
        }, body, keepalive:body.length < 15000});
        const reply = await res.json();
        if (!res.ok || !reply.ok) {
          if (res.status === 409) stale = true;
          throw Error(reply.msg || '请检查任务内容。');
        }
        data.revision = reply.revision;
        data.saved = reply.saved;
        return reply;
      } catch (error) {
        const msg = '未保存：' + (error instanceof TypeError ? '本机版未连接，请重新打开 RunNorm。' : error.message);
        el('tg-hint').textContent = msg;
        alert(msg);
        return {ok:false, msg};
      } finally { pending--; }
    });
    return queue;
  }
  addEventListener('beforeunload', e => {
    if (pending) { e.preventDefault(); e.returnValue = ''; }
  });
  function details(items) {
    const list = el('local-list');
    list.replaceChildren();
    function part(parent, tag, css, value) {
      const node = document.createElement(tag);
      node.className = css; node.textContent = value; parent.appendChild(node);
      return node;
    }
    for (const item of items) {
      if (item.kind !== 'remind') continue;
      const stamp = item.at.replace('T',' ');
      const button = part(list, 'button', 'pl', '');
      button.type = 'button';
      const template = document.createElement('template');
      button.dataset.p = template.id = 'local-time-'+list.childElementCount;
      part(button,'i','pd off','');
      part(button,'span','pn',item.title);
      part(button,'span','pf','仅本机');
      part(button,'span','px',stamp);
      part(template.content,'h3','',item.title);
      part(template.content,'p','dw-st off',stamp+' 北京 · '+item.label);
      part(template.content,'p','dw-what','这条提醒只在本机日程显示。要改时间，请到「任务」里点「编辑」。');
      list.appendChild(template);
    }
  }
  function agenda(row) {
    const now = new Date(Date.now()+8*36e5), date = now.toISOString().slice(0,10);
    const hm = now.toISOString().slice(11,16), today = [], later = [];
    const s = data.state;
    let count = 0, reminders = 0;
    for (const task of data.tasks) {
      const id = task.id;
      if (s.done[id]) continue;
      count++;
      const title = s.edits[id] || task.text;
      const due = s.due[id] ?? task.due;
      const times = s.remind[id] || [];
      reminders += times.length;
      function put(at, kind) {
        const day = at.slice(0,10), time = at.slice(11) || '截止';
        const next = day > date, late = day < date;
        const label = kind === 'manual' ? (late?'已过期':next?'截止日期':'今天截止') :
          late || (!next && time <= hm) ? '已到时间' : '仅本机';
        (next ? later : today).push({title, kind, href:'#tasks', id, label,
          at:day+'T'+(at.slice(11)||'23:59'), time:(day===date?'':day.slice(5).replace('-','/')+' ')+time});
      }
      if (due && !times.some(t => t.slice(0,10) === due)) put(due, 'manual');
      for (const t of times) put(t, 'remind');
    }
    function rows(items, current) {
      let mark = current ? '<div class="ar-now"><span>现在 '+hm+'</span></div>' : '';
      let html = '';
      for (const item of items.sort((a,b)=>a.at.localeCompare(b.at))) {
        if (mark && item.at > date+'T'+hm) { html += mark; mark = ''; }
        html += row(item.time, item, item.label, '').replace('<a ', '<a data-task="'+item.id+'" ');
      }
      return html + mark;
    }
    el('ag-day').textContent = (now.getUTCMonth()+1)+' 月 '+now.getUTCDate()+' 日 星期'+'日一二三四五六'[now.getUTCDay()];
    el('ag-sum').textContent = count+' 条未完成，'+reminders+' 个提醒 · 北京时间';
    el('ag-n1').textContent = today.length;
    el('ag-n2').textContent = later.length;
    el('ag').innerHTML = rows(today, true);
    el('ag-up').innerHTML = rows(later, false) || '<div class="ar"><span class="t">—</span><span class="n">暂无后续安排</span></div>';
    el('ag-man').innerHTML = today.length ? '' : '今天没有到期任务或提醒。<a href="#tasks">去任务添加</a>';
    el('local-count').textContent = '共 '+count+' 条未完成 · 只保存在这台电脑。点象限筛选，点任务编辑截止日和提醒。';
    details(today.concat(later));
    el('local-reminders').textContent = reminders+' 个任务提醒 · 只在日程显示，不会发到手机';
  }
  addEventListener('DOMContentLoaded', () => {
    el('rf').onclick = async () => {
      if (document.querySelector('.tked, #tkadd') && !confirm('有内容正在编辑。放弃未保存的输入并刷新？')) return;
      await queue;
      location.reload();
    };
    el('local-exit').onclick = async () => {
      if (!confirm('退出本机版？已保存的任务会保留。')) return;
      await queue;
      try {
        const res = await fetch('__exit', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
        if (!res.ok) throw Error();
        document.body.textContent = 'RunNorm 已退出。双击 RunNorm.cmd 可再次打开。';
      } catch { alert('本机版连接已断开，请在启动窗口确认是否退出。'); }
    };
    document.addEventListener('click', e => {
      const link = e.target.closest('a[data-task]');
      if (link) setTimeout(() => TG.open(link.dataset.task), 0);
    });
  });
  return {data, write, agenda};
})();
