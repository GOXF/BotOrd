// W09/W14: only a disposable preview. Keep the RunNorm renderer, replace its offline data source.
const fs = require('node:fs'), assert = require('node:assert/strict')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright-core')
const html = fs.readFileSync(process.argv[2], 'utf8')
assert(html.includes('id="rn-demo"') && html.includes("connect-src 'none'") && html.includes('function rnLocal('))
const url = pathToFileURL(process.argv[2]).href
;(async () => {
  const browser = await chromium.launch({executablePath:process.env.RUNNORM_CHROMIUM, headless:true,
    args:['--disable-background-networking','--disable-sync','--disable-extensions']})
  try {
    for (const width of [1366,900,390]) {
      const ctx = await browser.newContext({viewport:{width,height:850}, hasTouch:width<=900, locale:'zh-CN', offline:true, serviceWorkers:'block'})
      const errors = [], extra = []
      await ctx.route('**/*', r => r.request().url() === url ? r.continue() : r.abort())
      const page = await ctx.newPage()
      page.on('pageerror', e => errors.push(e.name))
      page.on('request', r => { if (r.url() !== url) extra.push(r.method()) })
      await page.goto(url + '#home')
      assert.equal(await page.locator('body').evaluate(b=>getComputedStyle(b).backgroundColor),'rgb(12, 16, 17)')
      assert.ok(await page.locator('#t1 > #ag:first-child .ar').count()>0)
      assert.equal(await page.locator('#t1 .rn-fold[open]').count(),0)
      if (width<=900) {
        // A synthesized hover used to move the menu between touch-down and click.
        await page.locator('nav a[href="#flow"]').tap()
        await page.locator('#flow.on').waitFor({timeout:5000})
        await page.locator('nav a[href="#workflow"]').tap()
      } else await page.goto(url + '#workflow')
      await page.locator('#cilive').waitFor({state:'visible',timeout:5000})
      const results = await page.evaluate(async () => {
        const live = document.querySelector('#workflow .wtab[data-p="live"]')
        const box = document.getElementById('cilive'), now = 1767403800
        const job = {id:7,repo:'demo',created:now-70,status:'queued',labels:['linux'],job:'待核验'}
        const data = {repos:['demo'],at:now-20,jobs:[],machines:[{name:'a1',ok:true}]}
        const ok = json => ({ok:true,json:async()=>json})
        const output = {}, timers = new Map(), original = window.rnLocal, delay = window.setTimeout
        let serial = -1
        window.setTimeout = (f,ms,...args) => {
          if (ms < 1 || ms > 301000) return delay(f,ms,...args)
          timers.set(serial,{f,ms}); return serial--
        }
        const clear = window.clearTimeout
        window.clearTimeout = id => { if (!timers.delete(id)) clear(id) }
        const tick = () => new Promise(resolve => delay(resolve,0))
        const runTimer = async ms => {
          for (const [id,timer] of timers) if (timer.ms === ms) {
            timers.delete(id); timer.f(); await tick(); return true
          }
          return false
        }
        const read = async reply => {
          window.rnLocal = (path,options) => path === '/__ci/state' ? reply() : original(path,options)
          live.click(); await tick()
        }
        const feed = body => read(async()=>ok(body))
        const message = () => box.textContent
        const unknown = () => message().includes('实况未知') && !box.querySelector('.cl-sum') &&
          !message().includes('没有任务在跑') && !message().includes('private-sample')
        const seen = () => /09:29:40/.test(message())
        const empty = () => !!box.querySelector('.cl-sum') && message().includes('0个排队')
        const one = () => !!box.querySelector('.cl-sum') && message().includes('1个排队')
        output.initial = unknown()
        await feed({...data,at:now-301})
        output.stale = unknown() && /09:24:59/.test(message())
        await feed({...data,at:now-300})
        output.boundary = empty()
        output.expiry = await runTimer(1) && unknown()
        await feed(data)
        output.empty = empty()
        await read(async()=>({...ok(data),ok:false,status:503}))
        output.http = unknown() && seen()
        await feed(data)
        await read(async()=>{throw Error('private-sample')})
        output.offline = unknown() && seen()
        await read(async()=>({ok:true,json:async()=>{throw Error('private-sample')}}))
        output.invalidJson = unknown() && seen()
        await feed({...data,at:now+1})
        output.future = unknown() && seen()
        await feed({...data,at:now-30})
        output.regression = unknown() && seen()
        await feed({...data,machines:[{name:'a1',ok:'false'}]})
        output.invalidMachine = unknown()
        await feed({...data,jobs:[{...job,repo:'not-listed'}]})
        output.unlisted = unknown()
        await feed({...data,jobs:[{...job,created:now+1}]})
        output.invalidCreation = unknown()
        await feed({...data,jobs:[job,{...job}]})
        output.deduplicated = one() && message().includes('机器能力未核实')
        await feed({...data,jobs:[job],machines:[{name:'fixture-runner',labels:['linux'],ok:true}]})
        output.reportedCapability = one() && box.querySelector('.cl-t .cl-ok')?.textContent.includes('fixture-runner')
        await feed({...data,jobs:[job,{...job,status:'in_progress'}]})
        output.conflict = unknown()
        let resolveOld
        await read(()=>new Promise(resolve=>{resolveOld=resolve}))
        await feed({...data,jobs:[job]})
        resolveOld(ok(data)); await tick()
        output.outOfOrder = one()
        await read(async()=>({ok:true,json:()=>new Promise(resolve=>{resolveOld=resolve})}))
        output.timeout = await runTimer(10000) && unknown() && seen()
        resolveOld(data); await tick()
        output.lateAfterTimeout = unknown()
        Object.defineProperty(box,'innerHTML',{configurable:true,set(){throw Error('private-sample')}})
        await feed(data)
        delete box.innerHTML
        output.renderFailure = unknown() && message().includes('显示异常') && seen()
        await feed({...data,jobs:[job],at:now})
        output.recovered = one()
        return output
      })
      console.log(JSON.stringify({width,checks:results,errors,extra}))
      assert.deepEqual(errors,[]); assert.deepEqual(extra,[])
      if (!Object.values(results).every(Boolean)) process.exitCode=1
      await ctx.close()
    }
  } finally { await browser.close() }
})().catch(error=>{console.error(error);process.exitCode=1})
