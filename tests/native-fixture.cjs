// Discover the original destinations from the pinned page, not the new renderer.
const {execFileSync} = require('node:child_process')
const {readFileSync} = require('node:fs')
module.exports = mode => {
  const data = JSON.parse(execFileSync('cargo', ['run','--offline','--locked','--quiet','--target-dir','target',
    '-p','runnorm','--example','browser_fixture','--',mode], {encoding:'utf8',maxBuffer:4*1024*1024}))
  if (mode === 'links') {
    const original = readFileSync('compat/199/console/src/template.html.in','utf8')
    const pages = new Set(['reflect','expiry','ag-reflect','ag-expiry','direction'])
    for(const [,key] of original.matchAll(/(?:<section id="|href="#)([\w-]+)"/g)) pages.add(key)
    for(const [,tab] of original.matchAll(/class="wtab[^"]*"[^>]*data-p="([\w-]+)"/g)) pages.add('workflow ['+tab+']')
    data.links = [...pages].sort().map(route => 'page:#'+route)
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
