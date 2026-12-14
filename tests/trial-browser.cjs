// Acceptance of the local test sheet itself. These are not participant results.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const {pathToFileURL}=require('node:url')
const {chromium}=require('playwright-core')
const html=path.resolve(process.argv[2]), url=pathToFileURL(html).href
const proof=process.argv[3] && path.resolve(process.argv[3])
;(async()=>{
 const browser=await chromium.launch({executablePath:process.env.RUNNORM_CHROMIUM||undefined,headless:true,args:['--disable-background-networking','--disable-sync','--disable-extensions']})
 const facts={mode:'automated-check-of-handout-not-human-evidence',runs:[],unexpected:[],errors:[]}
 try{
  for(const width of [1366,390]){
   const ctx=await browser.newContext({viewport:{width,height:850},locale:'zh-CN',offline:true,serviceWorkers:'block'})
   const page=await ctx.newPage()
   page.setDefaultTimeout(8000)
   page.on('pageerror',e=>facts.errors.push(e.message))
   page.on('request',r=>{if(r.url()!==url)facts.unexpected.push(r.method())})
   await ctx.route('**/*',r=>r.request().url()===url?r.continue():r.abort())
   await page.goto(url)
   assert(await page.locator('#intro').isVisible())
   assert(!await page.locator('#desk').isVisible())
   page.on('console',m=>{if(m.type()==='error')facts.errors.push(m.text())})
   if(proof&&width===1366)await page.screenshot({path:proof+'-intro.png'})
   const seen=new Set()
   for(let n=0;n<10;n++){
    await page.locator(n?'#next':'#start').click()
    await page.locator('#skip').waitFor({state:'visible'})
    const desk=page.frameLocator('#desk')
    await desk.locator('#home').waitFor({state:'visible'})
    const title=(await page.locator('#prompt').innerText()).split('：')[1]
    assert(!seen.has(title));seen.add(title)
    const all=desk.locator('#rn-today li[data-task]')
    assert.equal(await desk.locator('#rn-today li[data-task]:visible').count(),10)
    const hit=all.filter({has:desk.getByText(title,{exact:true})})
    if(width===390&&n===0){await page.locator('#skip').click();continue}
    if(width===390&&n===1){
     const wrong=all.filter({hasNot:desk.getByText(title,{exact:true})}).first().locator('summary')
     await wrong.click();await wrong.click()
    }
    if(width===390&&n===2)await new Promise(resolve=>setTimeout(resolve,10100))
    await hit.locator('summary').click()
    assert(await hit.locator('details[open]').isVisible())
    const row=await hit.locator('dl').evaluate(el=>Object.fromEntries([...el.children].map(d=>[d.firstElementChild.textContent,d.lastElementChild.textContent])))
    assert(row['等待'] && row['凭证'])
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1))
    assert(await page.evaluate(()=>document.querySelector("header").getBoundingClientRect().top===0))
    if(proof&&n===4)await page.screenshot({path:proof+'-trial-'+width+'.png'})
    const options=page.locator('#choices button')
    assert.equal(await options.count(),4)
    const right=row['等待']+' · '+row['凭证']
    await (width===390&&n===3?options.filter({hasNotText:right}).first():options.filter({hasText:right})).click()
   }
   const summary=await page.locator('#score').innerText()
   assert(summary.startsWith(width===390?'6 / 10':'10 / 10'),summary)
   const report=JSON.parse(await page.locator('#answers').inputValue())
   const results=report.answers
   assert.equal(new Set(results.map(row=>row[0])).size,10)
   if(width===390){
    assert.equal(results[0][1],null);assert.equal(results[1][2],3);assert(results[2][1]>10000)
    assert(results[3][0]!==results[3][3]||results[3][0]!==results[3][4])
   }
   if(proof)fs.writeFileSync(proof+'-answers-'+width+'.json',JSON.stringify(report),{flag:'wx'})
   await page.locator('#select').click()
   await page.reload()
   assert(!await page.locator('#report').isVisible())
   facts.runs.push({width,distinct:seen.size,summary,boundaryFailuresExercised:width===390?['skip','3 clicks','over 10s','incorrect']:[]})
   await ctx.close()
  }
  assert.equal(facts.unexpected.length+facts.errors.length,0)
  console.log(JSON.stringify(facts))
 }finally{
  if(proof)fs.writeFileSync(proof+'-trial-check.json',JSON.stringify(facts,null,2),{flag:'wx'})
  await browser.close()
 }
})().catch(e=>{console.error(e);process.exitCode=1})
