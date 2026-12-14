// #195/#197: measure actual visible destinations, not an inventory copied into a result.
const {execFileSync} = require('node:child_process')
const {chromium} = require('playwright-core')
const assert = require('node:assert/strict')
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
    state = encode(desk.read(now))
    html = page().replace(SNAPSHOT, SNAPSHOT.replace('</script>',state+'</script>'))
    response = {'__life/direction':notes.read('direction',now), '__life/reflect':notes.read('reflect',now),
                '__tasks/notifications':local_settings(db,PROJECT,int(now.timestamp()))}
    print(encode(dict(links=sorted(k for k in inventory() if k.startswith('page:')),
                      local=html,preview=synthetic()[1],response=response)))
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
      await ctx.route('**/*',route=>{
        const request=route.request(), addr=request.url(), key=addr.slice(url.length)
        if (request.method()==='GET' && addr.startsWith(url)){
          if (!key) return route.fulfill({contentType:'text/html; charset=utf-8',body:fixture[mode]})
          if (mode==='local' && Object.hasOwn(fixture.response,key)) return route.fulfill({json:fixture.response[key]})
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
      const badWidth=Object.keys(landings).filter(k=>landings[k].overflow>1)
      console.log(JSON.stringify({mode,width,total:Object.keys(landings).length,misses,badWidth,errors,unexpected}))
      results.push({misses,badWidth,errors,unexpected})
      await ctx.close()
    }
    for (const r of results) for (const failures of Object.values(r)) assert.deepEqual(failures,[])
  } finally {await browser.close()}
})().catch(e=>{console.error(e.message);process.exitCode=1})
