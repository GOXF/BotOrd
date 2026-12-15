// #195/#197: measure actual visible destinations, not an inventory copied into a result.
const {execFileSync} = require('node:child_process')
const {chromium} = require('playwright-core')
const assert = require('node:assert/strict')
const template = name => require('node:fs').readFileSync('templates/'+name+'.md','utf8').trim()
const python = (code,input) => JSON.parse(execFileSync(process.env.RUNNORM_PYTHON||'python',
  ['-B','-X','utf8','-c',code], {encoding:'utf8',input,maxBuffer:4*1024*1024}))
const fixture = python(`
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
sys.path.insert(0, 'baseline')
from compat import inventory
from runnorm.desk import Desk, PROJECT, BJ
from runnorm.local_notes import Personal
from runnorm.local_view import page, SNAPSHOT
from runnorm.notifications import local_settings
from runnorm.preview import synthetic
from runnorm.store import encode, open_store
with TemporaryDirectory() as tmp, closing(open_store(Path(tmp)/'links.db')) as db:
    now = datetime.now(BJ)
    desk = Desk(db)
    notes = Personal(desk)
    for i, label in enumerate(('第一张卡', '第二张卡')):
        desk.add(dict(text=label, q=1, group='', due='', remind='2032-06-05T0'+str(8+i)+':15'), i, now)
    before = desk.read(now)
    second, first = [t['id'] for t in before['tasks']]
    before['state']['edits'] = {first:'同一显示名', second:'同一显示名'}
    desk.save(before['state'], 2, now)
    history = desk.history({'id':first}, 3)
    state = encode(desk.read(now))
    html = page().replace(SNAPSHOT, SNAPSHOT.replace('</script>',state+'</script>'))
    response = {'__life/direction':notes.read('direction',now), '__life/reflect':notes.read('reflect',now),
                '__tasks/notifications':local_settings(db,PROJECT,int(now.timestamp()))}
    print(encode(dict(links=sorted(k for k in inventory() if k.startswith('page:')),
                      local=html,preview=synthetic()[1],response=response,history=history)))
`)
assert.equal(fixture.links.length,26)
const results = []
;(async () => {
  const browser=await chromium.launch({headless:true,executablePath:process.env.RUNNORM_CHROMIUM,
    args:['--disable-background-networking','--disable-sync','--disable-extensions']})
  try {
    for (const mode of ['local','preview']) for (const width of [1440,390]) {
      const touch=width<900, url='http://127.0.0.1:34567/links/'
      const ctx=await browser.newContext({viewport:{width,height:850},hasTouch:touch,isMobile:touch,locale:'zh-CN',serviceWorkers:'block'})
      const errors=[],unexpected=[],landings={}
      let reads=0
      await ctx.route('**/*',route=>{
        const request=route.request(), addr=request.url(), key=addr.slice(url.length)
        if (request.method()==='GET' && addr.startsWith(url)){
          if (!key) return route.fulfill({contentType:'text/html; charset=utf-8',body:fixture[mode]})
          if (mode==='local' && Object.hasOwn(fixture.response,key)) return route.fulfill({json:fixture.response[key]})
        }
        if (mode==='local' && addr===url+'__tasks/history' && request.method()==='POST'
          && request.headers()['if-match']==='3' && request.postDataJSON().id===fixture.history.id){
          reads++
          return route.fulfill({json:{ok:true,revision:3,view:fixture.history}})
        }
        unexpected.push(request.method());return route.abort()
      })
      const page=await ctx.newPage()
      page.setDefaultTimeout(4300)
      page.on('pageerror',e=>errors.push(e.name))
      for (const name of fixture.links) {
        const [hash,tab]=name.slice(5).split(' ')
        await page.goto('about:blank')
        await page.goto(url+hash)
        await page.evaluate(()=>document.fonts.ready)
        if (tab) await page.locator('.wtab[data-p="'+tab.slice(1,-1)+'"]')[touch?'tap':'click']()
        if (mode==='local' && hash.endsWith('reflect')) await page.locator('#rq textarea').first().waitFor()
        if (mode==='local' && hash==='#direction') await page.locator('#dir-edit:enabled').waitFor()
        if (hash==='#workflow' && tab==='[rules]') {
          const activate=loc=>touch?loc.tap():loc.press('Enter')
          const intake=page.locator('#rn-intake')
          await activate(intake.locator(':scope > summary'))
          if (mode==='local' && !touch) {
            for (const w of [901,930,958,1001]) {
              await page.setViewportSize({width:w,height:850})
              assert(await page.locator('#local-exit').evaluate(el=>el.getBoundingClientRect().right<=innerWidth))
            }
            await page.setViewportSize({width,height:850})
          }
          assert(await page.locator('#rn-opening').evaluate(el=>el.scrollHeight<=el.clientHeight+1))
          // Exercise both permission outcomes without touching the user's clipboard.
          await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{
            writeText:async text=>{if(window.denyCopy)throw Error('denied');window.copied=text}
          }}))
          for (const [id,source] of [['rn-opening','OPENING-SHORT'],['rn-steps','OPENING']]) {
            if (id==='rn-steps') await activate(intake.locator('details summary'))
            const box=page.locator('#'+id), button=intake.locator('button[data-copy="'+id+'"]')
            assert(await box.isVisible() && await box.evaluate(el=>el.readOnly))
            assert.equal(await box.inputValue(),template(source))
            await page.evaluate(()=>{window.denyCopy=false;window.copied=null})
            await activate(button)
            assert.equal(await page.evaluate(()=>window.copied),template(source))
            assert.equal(await button.evaluate(el=>el.nextElementSibling.textContent),'已复制')
            await page.evaluate(()=>{window.denyCopy=true;window.copied=null})
            await activate(button)
            assert.equal(await page.evaluate(()=>window.copied),null)
            assert(await box.evaluate(el=>el.selectionStart===0 && el.selectionEnd===el.value.length))
            assert.match(await button.evaluate(el=>el.nextElementSibling.textContent),/手动复制/)
          }
        }
        if (hash==='#materials') {
          const query=page.getByRole('searchbox',{name:'搜索历史参考资料'})
          const cards=page.locator('#materials [data-ref]:visible')
          assert.equal(await cards.count(),28)
          await query.fill('  TeNcEnt  规则管理 ')
          assert.equal(await cards.getAttribute('data-ref'),'teamai-cli')
          if (touch) await cards.locator('summary').tap()
          else await cards.locator('summary').press('Enter')
          assert((await cards.innerText()).includes('references/items/teamai-cli.md'))
          await query.fill('!不存在!')
          assert.equal(await cards.count(),0)
          assert.match(await page.locator('#ref-count').textContent(),/没有匹配/)
          await page.locator('#ref-clear')[touch?'tap':'click']()
          assert.equal(await cards.count(),28)
          assert.equal(await query.inputValue(),'')
        }
        const shown=await page.evaluate(()=>{
          const visible=s=>[...document.querySelectorAll(s)].filter(el=>el.getClientRects().length>0)
          const sections=visible('section')
          const panels=visible('#direction, .ag-p, #workflow .wpane')
          const pane=panels[0]
          return {section:sections.length===1?sections[0].id:null,panel:panels.length===1?(pane.dataset.p||pane.id):null,
            overflow:Math.max(0,document.documentElement.scrollWidth-document.documentElement.clientWidth)}
        })
        landings[name]=shown
      }
      const misses=python(`
import json,sys
from runnorm.retirement import _landing
print(json.dumps([k for k,v in json.load(sys.stdin).items() if not _landing(k,v)]))
`,JSON.stringify(landings))
      assert.equal(landings['page:#home'].panel,'t1')
      if (mode==='local') {
        await page.goto(url+'#flow')
        // Close before the opening animation, then reopen before the old close timer fires.
        await page.evaluate(()=>{
          document.querySelector('#local-list button').click()
          document.getElementById('dwx').click()
        })
        await page.locator('#dw').waitFor({state:'hidden'})
        assert.equal(await page.locator('#dwm.open').count(),0)
        await page.evaluate(()=>{
          const [a,b]=document.querySelectorAll('#local-list button')
          b.click();document.getElementById('dwx').click();a.click()
        })
        await page.waitForTimeout(300)
        assert(await page.locator('#dw.open').isVisible())
        await page.locator('#dwx').click()
        await page.locator('#dw').waitFor({state:'hidden'})
        await page.locator('#local-list button').filter({hasText:'08:15'})[touch?'tap':'click']()
        const task=page.getByRole('link',{name:'查看原任务',exact:true})
        if (touch) await task.tap()
        else await task.press('Enter')
        await page.locator('#dw').waitFor({state:'hidden'})
        const pane=page.locator(touch?'#tkdb':'#tkp')
        await pane.locator('h3:focus').waitFor()
        assert.equal(reads,0)
        await pane.locator('.lp-history summary')[touch?'tap':'click']()
        await pane.locator('.lp-history .lp-row').first().waitFor()
        const text=await pane.locator('.lp-history').innerText()
        assert(text.includes('第一张卡 → 同一显示名') && !text.includes('第二张卡'))
        assert.equal(reads,1)
      }
      const badWidth=Object.keys(landings).filter(k=>landings[k].overflow>1)
      console.log(JSON.stringify({mode,width,total:Object.keys(landings).length,misses,badWidth,errors,unexpected}))
      results.push({misses,badWidth,errors,unexpected})
      await ctx.close()
    }
    for (const r of results) for (const failures of Object.values(r)) assert.deepEqual(failures,[])
  } finally {await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1})
