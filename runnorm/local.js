// The original task editor still owns the controls. Only persistence and the agenda source change.
const RN = (() => {
  const data = JSON.parse(document.getElementById('local-data').textContent);
  const el = id => document.getElementById(id);
  const day = () => new Date(Date.now()+8*36e5).toISOString().slice(0,10);
  let queue = Promise.resolve(), pending = 0, stale = false;
  async function read(path) {
    const res = await fetch(path);
    if (!res.ok) throw Error('读取失败');
    return res.json();
  }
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
        if (reply.revision != null) data.revision = reply.revision;
        if (reply.saved) data.saved = reply.saved;
        if (reply.updated) for (const [id, at] of Object.entries(reply.updated)) {
          if (data.plans[id]) data.plans[id].updated = at;
        }
        return reply;
      } catch (error) {
        const msg = (path==='__tasks/history'?'未能读取任务记录：':path==='__tasks/review'?'未能读取复盘：':'未保存：') +
          (error instanceof TypeError ? '本机版未连接，请重新打开 RunNorm。' : error.message);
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
  function part(parent, tag, css, value) {
    const node = document.createElement(tag);
    node.className = css; node.textContent = value; parent.appendChild(node);
    return node;
  }
  function details(items) {
    const list = el('local-list');
    list.replaceChildren();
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
      part(template.content,'p','dw-what','这条提醒只在本机日程显示，不会发送消息。');
      const task = part(template.content,'a','lk','查看原任务');
      task.href='#tasks';task.dataset.task=item.id;
      list.appendChild(template);
    }
  }
  function agenda(row) {
    if (!el('ag')) return;
    const now = new Date(Date.now()+8*36e5), date = now.toISOString().slice(0,10);
    const hm = now.toISOString().slice(11,16), today = [], later = [];
    const s = data.state;
    const riskList=el('local-risks'), expiry=el('local-expiry');
    riskList.replaceChildren(); expiry.replaceChildren();
    function localRow(parent, task, title, info) {
      const box=part(parent,'div','lp-row','');
      const a=part(box,'a','',title);
      a.href='#tasks';a.dataset.task=task.id;
      part(box,'p','meta',info);
    }
    let count = 0, reminders = 0, risks = 0;
    for (const task of data.tasks) {
      const id = task.id;
      if (s.done[id]) continue;
      count++;
      const title = s.edits[id] || task.text;
      const due = s.due[id] ?? task.due;
      const times = s.remind[id] || [];
      const cycles = (data.schedules[id] || []).filter(r=>!r.paused && r.period!=='once');
      const plan = data.plans[id];
      const flags = [due && due < date && '逾期 '+due, plan.blocked,
        plan.depends.some(k => !s.done[k]) && '依赖未完成',
        plan.confirmed && plan.plan < date && '原计划未完 '+plan.plan].filter(Boolean);
      if (flags.length) {
        risks++;
        localRow(riskList,task,title,[task.proj,plan.owner||'待认领',...flags,plan.next,
          '任务更新 '+(plan.updated || '未知')].filter(Boolean).join(' · '));
      }
      if (due && Date.parse(due)-Date.parse(date)<=30*86400000) {
        localRow(expiry,task,title,task.proj+' · '+(due < date?'已逾期':due===date?'今天截止':'截止')+' '+due);
      }
      reminders += times.length + cycles.length;
      function put(at, kind, cycle) {
        const day = at.slice(0,10), time = at.slice(11) || '截止';
        const next = day > date, late = day < date;
        const label = kind === 'manual' ? (late?'已过期':next?'截止日期':'今天截止') :
          late || (!next && time <= hm) ? '已到时间' : '仅本机';
        (next ? later : today).push({title, kind, href:'#tasks', id,
          label:cycle ? (cycle.period==='daily'?'每天':'每周')+' · '+label : label,
          at:day+'T'+(at.slice(11)||'23:59'), time:(day===date?'':day.slice(5).replace('-','/')+' ')+time});
      }
      const scheduled = plan.confirmed && plan.plan;
      if (scheduled && scheduled !== due && !times.some(t => t.startsWith(scheduled))) {
        (scheduled > date ? later : today).push({title, kind:'manual', id, href:'#tasks',
          at:scheduled+'T00:00', label:scheduled < date ? '原计划未完' : '已确认',
          time:scheduled === date ? '计划' : scheduled.slice(5).replace('-','/')+' 计划'});
      }
      if (due && !times.some(t => t.slice(0,10) === due)) put(due, 'manual');
      for (const t of times) put(t, 'remind');
      for (const r of cycles) put(r.at, 'remind',r);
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
    el('ag-sum').textContent = stale ? '其他窗口已保存，请刷新核对今天的安排。' :
      count+' 条未完成，'+reminders+' 个提醒 · 北京时间';
    el('ag-n1').textContent = today.length;
    el('ag-n2').textContent = later.length;
    el('ag').innerHTML = rows(today, true);
    el('ag-up').innerHTML = rows(later, false) || '<div class="ar"><span class="t">—</span><span class="n">暂无后续安排</span></div>';
    el('ag-man').innerHTML = today.length ? '' : '今天没有到期任务或提醒。<a href="#tasks">去任务添加</a>';
    if (!risks) riskList.textContent='本机任务暂无逾期或等待记录。外部状态未知。';
    if (!expiry.childElementCount) expiry.textContent='暂无临近截止的本机任务。';
    el('plan-summary').textContent = '今日计划' + (risks ? ' · '+risks+' 项待核对' : '');
    el('local-count').textContent = '共 '+count+' 条未完成 · 只保存在这台电脑。点象限筛选，点任务编辑截止日和提醒。';
    details(today.concat(later));
    el('local-reminders').textContent = reminders+' 个任务提醒 · 只在日程显示，不会发到手机';
  }
  let calendarDay = day(), refreshing = false;
  async function rollover() {
    if (!el('ag') || pending || stale || refreshing) return;
    const stamp = new Date(Date.now()+8*36e5).toISOString().slice(0,19);
    const current = stamp.slice(0,10), previous = calendarDay, rev = data.revision;
    if (previous === current && !Object.values(data.schedules).some(rows =>
      rows.some(r => r.upcoming && r.upcoming+':00' < stamp))) return;
    if (previous !== current) RN.rolloverNotes(previous);
    refreshing = true;
    try {
      const snapshot=await read('__tasks/state');
      if (pending || rev !== data.revision || current !== day()) return;
      if (snapshot.revision !== rev) {
        stale = true;
        el('ag-sum').textContent='其他窗口已保存，请刷新核对今天的安排。';
        return;
      }
      data.schedules=snapshot.schedules;
      calendarDay=current;
      RN.redraw();
      if (previous !== current) {
        const review=el('review-day');
        review.max=current;
        if (review.value===previous) review.value=current;
        RN.planChanged();
      }
    } catch { el('ag-sum').textContent='提醒时间读取失败，请刷新核对。'; }
    finally { refreshing=false; }
  }
  addEventListener('DOMContentLoaded', () => {
    // Browser Back can leave the mobile drawer outside the visible task section.
    addEventListener('hashchange', () => {
      if (location.hash !== '#tasks' && el('tkdm').classList.contains('open')) el('tkdx').click();
    });
    el('rf').onclick = async () => {
      if (document.querySelector('.tked, #tkadd, #dir textarea, [data-dirty]') && !confirm('有内容正在编辑。放弃未保存的输入并刷新？')) return;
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
      if (!link || e.defaultPrevented || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      const drawer = link.closest('#dw');
      if (drawer) el('dwx').click();
      setTimeout(() => {
        TG.open(link.dataset.task);
        if (drawer) requestAnimationFrame(() => {
          const title = document.querySelector('#tkp h3, #tkd:not([hidden]) h3');
          if (title) { title.tabIndex=-1; title.focus(); }
        });
      }, 0);
    });
  });
  return {data, el, part, day, read, write, agenda, rollover};
})();
