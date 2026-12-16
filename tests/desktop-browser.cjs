// Real native process, clean profile, loopback only. Never open the user's RunNorm directory.
const {spawn} = require('node:child_process')
const fs = require('node:fs'), path = require('node:path'), os = require('node:os')
const {once} = require('node:events')
const {createInterface} = require('node:readline')
const assert = require('node:assert/strict')
const {chromium} = require('playwright-core')

const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'runnorm-ui-'))
const name = process.platform==='win32'?'runnorm.exe':'runnorm'
const exe = path.join(folder,name)
const source = path.resolve(process.argv[2]||path.join('target','release',name))
fs.copyFileSync(source,exe)
const env = {LOCALAPPDATA:folder,HOME:folder,TEMP:folder,TMP:folder,RUNNORM_NO_BROWSER:'1',
  PATH:process.platform==='win32'?path.join(process.env.SystemRoot,'System32'):'',SystemRoot:process.env.SystemRoot}
const errors=[],unexpected=[]
async function run(browser,width,edit) {
  const child=spawn(exe,['local'],{cwd:folder,env,windowsHide:true,stdio:['ignore','pipe','pipe']})
  const finished=once(child,'exit')
  const ctx=await browser.newContext({viewport:{width,height:900},hasTouch:width===390,isMobile:width===390,
    locale:'zh-CN',serviceWorkers:'block'})
  try {
    let url
    for await (const line of createInterface({input:child.stdout})) {
      const match=line.match(/http:\/\/127\.0\.0\.1:\d+\/[A-Za-z0-9_-]+\//)
      if (match) {url=match[0];break}
    }
    assert(url,'native startup failed')
    await ctx.route('**/*',route=>{
      const u=route.request().url()
      if (u.startsWith(url)) return route.continue()
      unexpected.push(route.request().method());return route.abort()
    })
    const page=await ctx.newPage()
    page.on('pageerror',e=>errors.push(e.name))
    page.on('console',m=>{if(m.type()==='error'&&/Content Security Policy/i.test(m.text()))errors.push('csp')})
    page.on('dialog',d=>d.accept())
    page.setDefaultTimeout(6500)
    const click=locator=>width===390?locator.tap():locator.click()
    const button=(where,name)=>where.getByRole('button',{name,exact:true})
    const snapshot=()=>page.evaluate(async()=>await (await fetch('__tasks/state')).json())
    const save=async(route,locator)=>{
      const req=page.waitForResponse(r=>r.url().endsWith(route)&&r.request().method()==='POST')
      await click(locator)
      const response=await req
      assert.equal(response.status(),200)
      return response.json()
    }
    await page.goto(url+'#tasks')
    await page.locator('#tasks.on').waitFor()
    if(edit){
      assert.equal((await snapshot()).tasks.length,0)
      await click(button(page,'＋ 任务'))
      const form=page.locator('#tkadd')
      await form.getByLabel('任务内容').fill('合成 · 页面建单')
      await form.locator('input[type=date]').fill('2032-06-06')
      await form.locator('input[type=datetime-local]').fill('2032-06-05T08:15')
      await save('__tasks/add',button(form,'添加'))
      await page.waitForFunction(()=>document.querySelector('#local-data')?.textContent.includes('合成 · 页面建单'))
      await click(page.getByText('合成 · 页面建单',{exact:true}).filter({visible:true}).first())
      const pane=page.locator('#tkp')
      await click(button(pane,'编辑'))
      await pane.getByLabel('任务内容').fill('合成 · 已改名')
      await pane.locator('.tked input[type=date]').fill('2032-06-07')
      await save('__tasks/state',button(pane,'保存'))
      const plan=pane.locator('.lp-edit').filter({hasText:'计划与依赖'})
      await click(plan.locator('summary').first())
      await plan.getByLabel('计划日').fill('2032-06-08')
      await plan.getByLabel('改期原因').fill('合成依赖')
      await plan.getByLabel('预计分钟').fill('30')
      await save('__tasks/plan',button(plan,'确认计划'))
    }
    const data=await snapshot()
    const key=data.tasks[0].id
    assert.equal(data.tasks.length,1)
    assert.equal(data.revision,3)
    assert.equal(data.state.edits[key],'合成 · 已改名')
    assert.equal(data.state.due[key],'2032-06-07')
    assert.equal(data.plans[key].plan,'2032-06-08')
    assert.equal(data.plans[key].confirmed,true)
    assert.equal(data.plans[key].deferral,'合成依赖')
    assert.equal(data.plans[key].minutes,30)
    assert.deepEqual(data.state.remind[key],['2032-06-05T08:15'])
    await page.goto(url+'#flow')
    await click(page.locator('#local-list button').filter({hasText:'08:15'}))
    const back=page.getByRole('link',{name:'查看原任务',exact:true})
    await click(back)
    const pane=page.locator(width===390?'#tkdb':'#tkp')
    await pane.locator('h3:focus').waitFor()
    assert((await pane.innerText()).includes('合成 · 已改名'))
    if (process.env.RUNNORM_TEST_SHOTS) await page.screenshot({path:path.join(process.env.RUNNORM_TEST_SHOTS,'native-'+width+'.png')})
    await page.goto(url+'#home')
    await click(page.locator('#local-exit'))
    await page.getByText('RunNorm 已退出。',{exact:false}).waitFor()
    assert.equal((await finished)[0],0)
    console.log(JSON.stringify({width,edit,reopened:!edit,revision:data.revision,exit:0,errors,unexpected}))
  } finally {
    if (child.exitCode===null) {child.kill();await finished}
    await ctx.close()
  }
}
;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.RUNNORM_CHROMIUM,headless:true,args:['--disable-background-networking','--disable-sync','--disable-extensions']})
  try {
    await run(browser,1440,true)
    await run(browser,390,false)
    assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[])
  } finally {
    await browser.close()
    if (path.dirname(folder)===os.tmpdir() && path.basename(folder).startsWith('runnorm-ui-')) fs.rmSync(folder,{recursive:true,force:true})
  }
})().catch(e=>{console.error(e.message.replace(/http:\/\/127\.0\.0\.1:\d+\/[^/]+\//g,'[loopback]/'));process.exitCode=1})
