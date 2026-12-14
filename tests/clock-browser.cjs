// Run from the project root. The clock moves, never the system clock or a user's ledger.
const {execFileSync} = require('node:child_process')
const {chromium} = require('playwright-core')
const assert = require('node:assert/strict')
const fixture = JSON.parse(execFileSync(process.env.RUNNORM_PYTHON || 'python', ['-B','-X','utf8','-c', `
from datetime import datetime
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from runnorm.desk import Desk, PROJECT
from runnorm.local_notes import Personal
from runnorm.local_view import page, SNAPSHOT
from runnorm.notifications import local_settings
from runnorm.store import encode, open_store
with TemporaryDirectory() as tmp, closing(open_store(Path(tmp)/'clock.db')) as db:
    times = [datetime.fromisoformat('2026-12-'+t+'+08:00') for t in ('14T23:56:00','14T23:57:15','14T23:58:15','15T00:01:00')]
    now = times[0]
    desk = Desk(db)
    desk.add(dict(text='昨日确认项', group='', q=2, due='', remind='2026-12-14T23:57'), 0, now)
    key = desk.read(now)['tasks'][0]['id']
    desk.adjust(dict(id=key, action='repeat', period='daily', local='2026-12-14T23:58', zone='Asia/Shanghai'), 1, now)
    desk.set_plan(dict(id=key, action='confirm', plan='2026-12-14', fields=dict(minutes=30)), 2, now)
    desk.add(dict(text='今天截止项', group='', q=1, due='2026-12-15'), 3, now)
    notes = Personal(desk)
    notes.save('reflect', dict(date='2026-12-14',slot='09:00',a='昨日记录'), 4, times[1])
    states = [desk.read(t) for t in times]
    drafts = [desk.preview({}, 5, t) for t in times]
    html = page().replace(SNAPSHOT, SNAPSHOT.replace('</script>',encode(states[0])+'</script>'))
    assert '昨日记录' not in html and '昨日记录' not in encode(drafts)
    print(encode(dict(html=html, times=[int(t.timestamp()*1000) for t in times], states=states, drafts=drafts,
        prefs=local_settings(db,PROJECT,int(now.timestamp())), notes=notes.read('reflect',now))))
`], {encoding:'utf8'}))

;(async () => {
  const browser = await chromium.launch({executablePath:process.env.RUNNORM_CHROMIUM, headless:true,
    args:['--disable-background-networking','--disable-sync','--disable-extensions']})
  let ok = true
  try {
    for (const width of [1440,390]) {
      const ctx = await browser.newContext({viewport:{width,height:860},hasTouch:width===390,locale:'zh-CN',serviceWorkers:'block'})
      const url = 'http://127.0.0.1:34567/clock/'
      const errors = [], extra = [], writes = []
      let phase = 0, reads = 0, notes = 0
      await ctx.route('**/*', r => {
        const req = r.request(), path = req.url().slice(url.length), method = req.method()
        if (req.url() === url) return r.fulfill({contentType:'text/html; charset=utf-8',body:fixture.html})
        if (req.url().startsWith(url)) {
          if (path==='__tasks/notifications' && method==='GET') return r.fulfill({json:fixture.prefs})
          if (path==='__tasks/state' && method==='GET') {reads++;return r.fulfill({json:fixture.states[phase]})}
          if (path==='__tasks/draft' && method==='POST') return r.fulfill({json:{ok:true,revision:5,view:fixture.drafts[phase]}})
          if (path==='__life/reflect' && method==='GET') {notes++;return r.fulfill({json:fixture.notes})}
          if (path==='__life/reflect' && method==='POST') {
            writes.push(req.postDataJSON().date)
            return r.fulfill({json:{ok:true,revision:6,saved:'2026-12-15 00:01:00'}})
          }
        }
        extra.push(method);return r.abort()
      })
      const page = await ctx.newPage()
      page.setDefaultTimeout(4000)
      page.on('pageerror', e => errors.push(e.message))
      await page.clock.setFixedTime(fixture.times[0])
      await page.goto(url)
      const tick = async i => {
        phase = i
        await page.clock.setFixedTime(fixture.times[i])
        await page.evaluate(async()=>{await RN.rollover();RN.redraw()})
      }
      const rows = page.locator('#plan-rows > .lp-row')
      const row = rows.filter({hasText:'昨日确认项'})
      await page.locator('#local-plan > summary').click()
      await row.waitFor()
      const pending = row.getByLabel('改期原因')
      await pending.fill('还没提交')
      const next = async value => (await row.innerText()).includes('下次提醒 '+value)
      assert(await next('2026-12-14 23:57'))
      await tick(0)
      assert.equal(reads,0)
      await tick(1)
      const once = await next('2026-12-14 23:58')
      await tick(2)
      const cycle = await next('2026-12-15 23:58')
      const retained = await pending.inputValue()==='还没提交'
      assert.equal(notes,0)
      await page.locator('[data-ag="ag-reflect"]').click()
      const note = page.locator('#rq textarea').first()
      await note.waitFor()
      assert.equal(await note.inputValue(),'昨日记录')
      const editing = width===390
      if (editing) await note.fill('午夜前未提交的回答')
      // A failed calendar read must not leave yesterday labelled as today in personal notes.
      await page.clock.setFixedTime(fixture.times[3])
      await page.evaluate(async()=>{
        const original=window.fetch
        window.fetch=async()=>({ok:false})
        try {await RN.rollover()} finally {window.fetch=original}
      })
      assert.equal(await page.locator('#rf-day option').first().getAttribute('value'),'2026-12-15')
      await tick(3)
      await page.waitForFunction(()=>document.querySelector('#plan-rows').textContent.includes('确认计划未完成'))
      const selected = await page.locator('#rf-day').inputValue()
      const today = await page.locator('#rf-day option').first().getAttribute('value')==='2026-12-15'
      const answer = selected===(editing?'2026-12-14':'2026-12-15') && await note.inputValue()===(editing?'午夜前未提交的回答':'')
      const review = await page.locator('#review-day').inputValue()==='2026-12-15'
      const risk = (await rows.first().textContent()).includes('昨日确认项')
      assert.match(await page.locator('#local-risks').textContent(),/任务更新 2026-12-14 23:56/)
      assert.equal(await pending.inputValue(),'还没提交')
      assert.equal(await row.getAttribute('data-dirty'),'true')
      assert.equal(reads,3)
      if (editing) {
        const saved=page.waitForResponse(r=>r.url().endsWith('__life/reflect') && r.request().method()==='POST')
        await note.blur()
        await saved
      } else {
        // Nominal reads are coalesced. A slow old snapshot must not overwrite a later save.
        const check = await page.evaluate(async () => {
          const original = window.fetch
          let answer, count=0
          const key=Object.keys(RN.data.schedules)[0], r=RN.data.schedules[key][0]
          r.upcoming='2026-12-14T23:57'
          window.fetch=()=>new Promise(resolve=>{answer=resolve;count++})
          const first=RN.rollover()
          await RN.rollover()
          RN.data.revision++
          answer({ok:true,json:async()=>({revision:5,schedules:{}})})
          await first
          const held=count===1 && RN.data.schedules[key][0]===r
          window.fetch=async()=>({ok:false})
          await RN.rollover()
          const failed=RN.el('ag-sum').textContent.includes('读取失败')
          window.fetch=async()=>({ok:true,json:async()=>({revision:7,schedules:{}})})
          await RN.rollover()
          RN.redraw()
          window.fetch=original
          return held && failed && RN.data.schedules[key][0]===r && RN.el('ag-sum').textContent.includes('其他窗口')
        })
        assert(check)
      }
      const result={width,once,cycle,retained,today,answer,review,risk,correctDay:writes.join()===(editing?'2026-12-14':''),
        personalOnDemand:notes===1,quiet:extra.length===0&&errors.length===0}
      console.log(JSON.stringify(result))
      if (!Object.values(result).every(Boolean)) ok=false
      assert.deepEqual(errors,[])
      assert.deepEqual(extra,[])
      await ctx.close()
    }
  } finally {await browser.close()}
  if (!ok) process.exitCode=1
})().catch(e=>{console.error(e);process.exitCode=2})
