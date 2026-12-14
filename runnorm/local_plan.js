// Extend the existing #199 detail drawer and agenda. The Book, not these rows, owns the plan.
(() => {
  const {el, part, data, day, write} = RN;
  const title = t => data.state.edits[t.id] || t.text;
  const edits = new Map();
  let view, dirty = true;
  function button(parent, text, fn, primary=false) {
    const b = part(parent, 'button', primary ? 'tb pri' : 'tb', text);
    b.type = 'button';
    b.onclick = async () => {
      b.disabled = true;
      try { await fn(); } finally { b.disabled = false; }
    };
    return b;
  }
  function input(parent, label, type, value, max=300) {
    const l = part(parent, 'label', '', label+' ');
    const box = part(l, 'input', '', '');
    box.type = type;
    if (type === 'text') box.maxLength = max;
    if (type === 'number') { box.min = 0; box.max = max; box.required = true; }
    box.value = value;
    return box;
  }
  function link(parent, id, title) {
    const a = part(parent, 'a', '', title);
    a.href = '#tasks'; a.dataset.task = id;
  }
  async function change(payload, fromTask) {
    const r = await write('__tasks/plan', payload);
    if (!r.ok) return;
    const task = data.tasks.find(t => t.id === payload.id);
    data.plans[task.id] = r.plan;
    task.proj = r.plan.project_label || '本机';
    edits.delete(task.id);
    el('tg-hint').textContent = '已保存到本机 '+r.saved;
    if (fromTask) TG.open(task.id);
    else TG.refresh();
    RN.redraw();
    RN.planChanged();
  }
  // Refresh only time labels: replacing a drawer or draft would discard unsaved input.
  function clockText(node, value) {
    node.classList.add('lp-clock');
    node.showTime = () => {
      const text = value();
      if (node.textContent !== text) node.textContent = text;
    };
    node.showTime();
  }
  RN.refreshTimes = () => document.querySelectorAll('.lp-clock').forEach(n=>n.showTime());
  function nextReminder(id) {
    const times = (data.schedules[id] || []).filter(t=>!t.paused);
    const next = times.map(t=>t.upcoming).filter(Boolean).sort()[0];
    if (!next) return times.length?'提醒已到时间':'未设提醒';
    return Date.parse(next+':00+08:00') < Date.now() ? '提醒时间待更新' : '下次提醒 '+next.replace('T',' ');
  }
  function reminders(pane, task, kv) {
    const times = data.schedules[task.id] || [];
    const names = {once:'一次', daily:'每天', weekly:'每周'};
    const cycles = () => (data.schedules[task.id] || []).filter(r=>r.period!=='once' && !r.paused);
    if (cycles().length) clockText(kv('周期提醒',''),()=>cycles().map(r=>names[r.period]+' · '+r.at.replace('T',' ')).join('、'));
    if (times.some(r=>r.paused)) kv('已暂停',times.filter(r=>r.paused).length+' 个提醒');
    const box = part(pane,'details','lp lp-times','');
    part(box,'summary','','管理提醒');
    box.ontoggle = () => {
      if (!box.open || box.childElementCount>1) return;
      part(box,'p','meta','仅预览，未安排发送。显示北京时间；周期按所选时区计算。');
      async function adjust(payload) {
        const reply = await write('__tasks/reminder',{id:task.id,...payload});
        if (!reply.ok) return;
        data.schedules = reply.schedules;
        if (reply.remind.length) data.state.remind[task.id] = reply.remind;
        else delete data.state.remind[task.id];
        TG.open(task.id);
        el('tg-hint').textContent='提醒已保存到本机 '+reply.saved;
        RN.redraw();RN.planChanged();
        const current = document.querySelector('#tkp .lp-times, #tkd:not([hidden]) .lp-times');
        if (current) current.open=true;
      }
      for (const r of times) {
        const line = part(box,'div','lp-row','');
        const current = () => (data.schedules[task.id] || []).find(t=>t.name===r.name) || r;
        clockText(part(line,'b','',''),()=>names[r.period]+' · '+current().at.replace('T',' ')+
          (r.paused?' · 已暂停':current().deferred?' · 已稍后':''));
        if (r.period!=='once') clockText(part(line,'p','meta',''),()=>{
          const t = current();
          return t.zone+' · 起始 '+t.local.replace('T',' ')+
            (t.upcoming && t.upcoming!==t.at?' · 下次 '+t.upcoming.replace('T',' '):'');
        });
        const bar=part(line,'div','lp-tools','');
        const act=action=>adjust({action,name:r.name,revision:r.revision});
        if (r.paused) {
          const late = () => r.period==='once' && Date.parse(r.at+':00+08:00')<=Date.now();
          const resume = button(bar,'恢复',()=>act(late()?'resume_later':'resume'));
          clockText(resume,()=>late()?'10 分钟后恢复':'恢复');
        } else {
          button(bar,'暂停',()=>act('pause'));
          button(bar,'稍后 10 分钟',()=>act('later'));
        }
        button(bar,'取消提醒',()=>{if(confirm('取消这项提醒？不会删除任务。')) return act('cancel')});
      }
      const form = part(box,'div','lp-tools','');
      const first = input(form,'开始时间','datetime-local',''); first.required = true;
      const period = part(form,'select','','');
      period.setAttribute('aria-label','重复频率');
      period.add(new Option('每天','daily'));period.add(new Option('每周','weekly'));
      const zone = part(form,'select','','');zone.setAttribute('aria-label','提醒时区');
      for (const z of data.zones) zone.add(new Option(z==='Asia/Shanghai'?'北京时间':z,z));
      button(form,'添加周期提醒',()=>{
        if (first.reportValidity()) return adjust({action:'repeat',local:first.value,period:period.value,zone:zone.value});
      });
      form.oninput=()=>box.dataset.dirty='true';
    };
  }
  function records(pane, id) {
    const box = part(pane,'details','lp lp-history','');
    part(box,'summary','','任务记录');
    box.ontoggle = async () => {
      if (!box.open || box.childElementCount > 1) return;
      const message = part(box,'p','meta','正在读取…');
      const reply = await write('__tasks/history',{id});
      if (!box.isConnected) return;
      if (!reply.ok || reply.view.id !== id) { message.remove(); box.open=false; return; }
      message.textContent='改名、截止日、计划与完成状态 · 北京时间，最新在前';
      for (const row of reply.view.rows) {
        const entry = part(box,'div','lp-row','');
        part(entry,'div','meta','第 '+row.rev+' 版'+(row.at?' · '+row.at:''));
        for (const change of row.changes) part(entry,'div','',change);
      }
    };
  }
  RN.planDetails = (pane, task, done, kv) => {
    const p = data.plans[task.id];
    if (task.due && task.due !== (data.state.due[task.id] ?? task.due)) kv('原截止',task.due);
    if (p.plan) kv('计划', p.plan+' · '+(p.confirmed?'已确认':'草稿'));
    if (p.owner) kv('负责人',p.owner);
    if (p.minutes) kv('预计',p.minutes+' 分钟 · P'+p.priority);
    if (p.commitment) kv('承诺',p.commitment);
    if (p.deferral) kv('改期原因',p.deferral);
    if (p.blocked) kv('等待',p.blocked);
    if (p.next) kv('下一步',p.next);
    if (p.depends.length) kv('依赖',data.tasks.filter(t=>p.depends.includes(t.id))
      .map(t => title(t)+(data.state.done[t.id]?'（已完成）':'（未完成）')).join('、'));
    if (done) return records(pane,task.id);
    reminders(pane,task,kv);
    const box = part(pane,'details','lp lp-edit','');
    part(box,'summary','','计划与依赖');
    box.ontoggle = () => {
      if (!box.open || box.childElementCount > 1) return;
      const area = part(box,'div','lp-tools','');
      const project = input(area,'项目','text',p.project_label,60);
      project.placeholder = '本机';
      const owner = input(area,'负责人','text',p.owner,60);
      owner.placeholder = '仅记录，不派工';
      const date = input(area,'计划日','date',p.plan);
      const minutes = input(area,'预计分钟','number',p.minutes,100000);
      const priority = input(area,'优先级','number',p.priority,4);
      priority.min = 1;
      const promise = input(area,'承诺','text',p.commitment);
      const block = input(area,'等待原因','text',p.blocked);
      const next = input(area,'下一步','text',p.next);
      const reason = input(area,'改期原因','text',p.deferral);
      part(box,'div','meta','P1 最优先 · 0 分钟为未估时。计划与截止日、手工提醒分开保存。');
      const others = data.tasks.filter(t=>t.id!==task.id && (!data.state.done[t.id] || p.depends.includes(t.id)));
      if (others.length) {
        const deps = part(box,'details','','');
        part(deps,'summary','','依赖任务（已选 '+p.depends.length+'）');
        const list = part(deps,'div','deps','');
        for (const t of others) {
          const label = part(list,'label','','');
          const cb = part(label,'input','',''); cb.type = 'checkbox'; cb.value = t.id;
          cb.checked = p.depends.includes(t.id);
          part(label,'span','',title(t));
        }
        list.onchange = () => deps.firstChild.textContent = '依赖任务（已选 '+list.querySelectorAll(':checked').length+'）';
      }
      box.oninput = () => box.dataset.dirty = 'true';
      const bar = part(box,'div','lp-tools','');
      function save(action) {
        if (![date, minutes, priority].every(n => n.reportValidity())) return;
        const fields = {project_label:project.value.trim(), owner:owner.value.trim(), minutes:+minutes.value,
          priority:+priority.value, commitment:promise.value.trim(), blocked:block.value.trim(), next:next.value.trim(),
          depends:[...box.querySelectorAll('input:checked')].map(x=>x.value)};
        return change({id:task.id, action, fields, plan:date.value, reason:reason.value.trim()}, true);
      }
      button(bar, p.confirmed?'保存信息':'保存草稿', ()=>save('save'));
      button(bar,'确认计划',()=>save('confirm'),true);
      if (p.plan) button(bar,'取消计划',()=>{
        if (confirm('清除计划日和改期原因？任务、截止日和提醒不变。')) return change({id:task.id,action:'clear'},true);
      });
    };
    records(pane,task.id);
  };
  function refresh() {
    const date = el('plan-day').value, project = el('plan-project').value, owner = el('plan-owner').value;
    let visible = 0, left = view.capacity;
    for (const box of el('plan-rows').children) {
      const d = box.dataset;
      if (d.date===view.day) left -= Number(d.minutes);
      box.hidden = !!((date && d.date!==date)||(project && d.project!==project)||(owner && d.owner!==owner));
      if (!box.hidden) visible++;
    }
    el('plan-left').textContent = (left<0?'超出 ':'草稿余量 ')+Math.abs(left)+' 分钟';
    el('plan-left').className = left<0?'warn':'';
    el('plan-count').textContent = visible ? visible+' 项' : '没有符合条件的未完成任务';
  }
  function renderDraft() {
    const rows = view.rows.filter(r=>!r.final), root = el('plan-rows');
    root.replaceChildren();
    for (const key of ['project','owner']) {
      const select = el('plan-'+key), prev = select.value;
      const values = [...new Set(rows.map(r=>r[key]))].sort();
      select.replaceChildren(new Option('全部',''),...values.map(v=>new Option(v,v)));
      if (values.includes(prev)) select.value = prev;
    }
    for (const r of rows) {
      const draft = edits.get(r.id) || {date:r.suggest, reason:r.suggest===r.prior ? r.reason : ''};
      const box = part(root,'div','lp-row','');
      Object.assign(box.dataset,{date:draft.date,project:r.project,owner:r.owner,minutes:r.minutes});
      if (edits.has(r.id)) box.dataset.dirty='true';
      link(box,r.id,r.title);
      const state = part(box,'span','lp-title','');
      const flags = [r.block, r.deviation?'确认计划未完成':r.carry?'此前未完（'+r.prior+'）':'',
        r.due && r.due<view.day?'已逾期':r.due===view.day?'今天截止':'',r.commitment && '承诺：'+r.commitment];
      if (flags.some(Boolean)) part(box,'div','warn',flags.filter(Boolean).join(' · '));
      if (r.suggest!==r.prior && r.reason) part(box,'p','meta','建议调整：'+r.reason);
      const info = part(box,'p','meta',[r.project,r.owner,'P'+r.priority,r.minutes?r.minutes+' 分钟':'未估时',
        '原截止 '+(r.original_due||'未设'),'现截止 '+(r.due||'未设')].join(' · ')+' · ');
      clockText(part(info,'span','',''),()=>nextReminder(r.id));
      if (r.confirmed) part(box,'p','meta','已确认 '+r.prior+(data.plans[r.id].deferral?' · '+data.plans[r.id].deferral:''));
      const bar = part(box,'div','lp-tools','');
      const chosen = input(bar,'计划日','date',draft.date);
      chosen.required = true;
      const reason = input(bar,'改期原因','text',draft.reason);
      reason.placeholder = r.reason || '改期时填写';
      function status() {
        state.textContent = r.confirmed && chosen.value===r.prior && !edits.has(r.id) ? '已确认' : '建议 · 待确认';
      }
      status();
      bar.oninput = () => {
        if (el('plan-day').value && chosen.value!==el('plan-day').value) el('plan-day').value='';
        box.dataset.date = chosen.value; box.dataset.dirty = 'true';
        edits.set(r.id,{date:chosen.value,reason:reason.value});
        status();refresh();
      };
      button(bar,'确认计划',()=>{
        if (!chosen.reportValidity()) return;
        return change({id:r.id,action:'confirm',plan:chosen.value,reason:reason.value.trim(),day:view.day},false);
      },true);
      const facts = part(box,'details','','');
      part(facts,'summary','','查看依据');
      part(facts,'p','meta','本机读取 '+new Date(r.at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+
        ' · 等待：'+(r.block||'无')+' · 下一步：'+r.next+' · PR、检查、资源和执行回执：未知（未接入）');
    }
    refresh();
  }
  async function preview(reset=false) {
    const cap = el('plan-minutes');
    if (!reset && !cap.reportValidity()) return;
    const reply = await write('__tasks/draft',reset ? {} : {capacity:+cap.value});
    if (!reply.ok) return;
    view = reply.view; dirty = false; cap.value = view.capacity;
    renderDraft();
  }
  RN.planChanged = () => {
    dirty = true;
    if (el('local-plan').open) preview(!view || day()!==view.day);
    if (el('local-review').open) review();
  };
  async function review() {
    const date = el('review-day'), root = el('review-rows'), selected = date.value;
    date.max = day();
    el('review-mark').hidden = true;
    root.replaceChildren();
    if (!date.reportValidity()) return;
    const reply = await write('__tasks/review',{day:selected});
    if (selected !== date.value) return;
    if (!reply.ok || reply.view.day !== selected) {
      root.textContent='无法核对当天的任务记录，请重试。';
      return;
    }
    root.replaceChildren();
    el('review-mark').hidden = selected!==day() || !data.tasks.length;
    const task = el('review-task'), previous = task.value;
    task.replaceChildren(...data.tasks.map(t=>new Option(title(t),t.id)));
    if (previous) task.value = previous;
    for (const row of reply.view.rows) {
      const box = part(root,'div','lp-row','');
      link(box,row.legacy,row.title);
      const marks = row.activity.map(m=>(m.done?'本机标完成 ':'取消完成 ')+m.at.slice(11));
      part(box,'p','meta',[row.moved?'原计划已确认 · '+row.moved:row.planned?'计划已确认':'当天无确认计划',marks.join(' → ')||'当天无完成记录',
        ...row.facts,row.deferred,row.unknown,row.inference].filter(Boolean).join(' · '));
      if (row.proofs.length) part(box,'p','meta','标记凭据：'+row.proofs.map(v=>v.slice(0,12)).join('、'));
      if (row.adopted) link(box,row.adopted,row.new_reasons?'查看原待办 · 新增标记未采纳':'已采纳 · 查看待办');
      else if (row.suggestion && selected===day()) button(box,'采纳为明日待办',async()=>{
        if (!confirm('为「'+row.title+'」添加一条明日复核任务？')) return;
        const saved=await write('__tasks/reflect',{day:selected,suggestion:row.suggestion,confirm:true});
        if (!saved.ok) return;
        try {
          const latest = await RN.read('__tasks/state');
          if (latest.revision !== data.revision) throw Error();
          TG.extend(latest); // planChanged refreshes the open review as well.
        } catch { root.textContent='采纳已保存，请刷新查看最新任务。'; }
      });
    }
    if (!root.childElementCount) root.textContent='当天没有确认计划、完成变动或复盘标记。';
  }
  addEventListener('DOMContentLoaded',()=>{
    el('local-plan').ontoggle=()=>{
      if (el('local-plan').open && (dirty || !view || view.day!==day())) preview(!view || view.day!==day());
    };
    el('plan-preview').onclick=()=>preview();
    el('plan-capacity').onclick=async()=>{
      const cap=el('plan-minutes');
      if (!view || !cap.reportValidity()) return;
      const saved=await write('__tasks/capacity',{day:view.day,capacity:+cap.value});
      if (saved.ok) {await preview();el('plan-left').textContent+=' · 容量已保存';}
    };
    for (const key of ['day','project','owner']) el('plan-'+key).onchange=()=>{if(view)refresh()};
    el('review-day').value=el('review-day').max=day();
    el('local-review').ontoggle=()=>{if(el('local-review').open)review()};
    el('review-load').onclick=el('review-day').onchange=review;
    el('review-save').onclick=async()=>{
      const id=el('review-task').value, marker=el('review-marker').value;
      if (!id || !confirm('将「'+marker+'」作为这条任务的复盘标记保存？')) return;
      const saved=await write('__tasks/reflect',{id,marker,day:el('review-day').value});
      if (saved.ok) await review();
    };
  });
})();
