// Compare the frozen public destinations against actual browser navigation.
const {execFileSync} = require('node:child_process')
const {readFileSync} = require('node:fs')
module.exports = mode => {
  const data = JSON.parse(execFileSync('cargo', ['run','--offline','--locked','--quiet','--target-dir','target',
    '-p','runnorm','--example','browser_fixture','--',mode], {encoding:'utf8',maxBuffer:4*1024*1024}))
  if (mode === 'links') {
    const inventory = JSON.parse(readFileSync('compat/routes.json','utf8'))
    data.links = Object.keys(inventory).filter(k=>inventory[k].channel==='page').sort()
    data.landed = (name,{section,panel}) => {
      const route = name.slice(6)
      if (/^(ag-)?(reflect|expiry)$/.test(route)) return section==='home' && panel==='ag-'+route.replace(/^ag-/,'')
      if (route==='direction') return section==='tasks' && panel==='direction'
      if (route.startsWith('workflow [')) return section==='workflow' && panel===route.slice(10,-1)
      return section===route
    }
  }
  return data
}
