#!/usr/bin/env python3
"""把页面换成「补货了 · 全球雷达」(design.buhuole.com/#pulse) 的深色配色（Hark 2026-12-12，用户要求）。
用法：theme.py 输入.html 输出.html   —— 改 <style> 里的颜色/圆角，并在末尾加 pulse 样式；也改流程图 SVG 的颜色。"""
import re, sys, colorsys

BG = '#0c1011'; SURF = '#111617'; SOFT = '#161d1f'; SOFT2 = '#1b2325'; HAIR = '#283032'; HAIR2 = '#343d40'
FG = '#f1f5ef'; MUTED = '#9ba5a5'; FAINT = '#6f7979'; ACC = '#d0fa48'; INK = '#101400'
HUE = {'blue': ACC, 'red': '#fc8c85', 'green': '#c9f650', 'amber': '#d4bd8d', 'violet': '#b7a8ff', 'cyan': '#7fd6e0', 'pink': '#f59ac8'}

def rgb(h):
    h = h.lstrip('#')
    if len(h) == 3: h = ''.join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))

def hx(c): return '#%02x%02x%02x' % tuple(max(0, min(255, round(v * 255))) for v in c)
def mix(a, b, t): A, B = rgb(a), rgb(b); return hx(tuple(x * t + y * (1 - t) for x, y in zip(A, B)))

def fam(h):
    r, g, b = rgb(h); H, L, S = colorsys.rgb_to_hls(r, g, b); H *= 360
    ch = max(r, g, b) - min(r, g, b)
    if (L > .9 and ch < .02) or (L <= .9 and ch < .13): return None, L
    if H < 18 or H >= 340: f = 'red'
    elif H < 50: f = 'amber'
    elif H < 165: f = 'green'
    elif H < 200: f = 'cyan'
    elif H < 245: f = 'blue'
    elif H < 290: f = 'violet'
    else: f = 'pink'
    return f, L

def remap(h, prop):
    f, L = fam(h)
    bgp = prop.startswith('background') or prop in ('fill',)
    bdp = 'border' in prop or prop in ('outline', 'stroke', 'box-shadow', 'text-decoration-color')
    if f is None:  # 灰
        if bgp:
            if L > .985: return SURF
            if L > .9: return SOFT
            if L > .7: return SOFT2
            if L > .35: return HAIR2
            if L > .2: return SOFT2
            return BG
        if bdp:
            return HAIR if L > .8 else HAIR2 if L > .55 else '#4a5456'
        # 文字
        if L < .3: return FG
        if L < .5: return '#c4cdcb'
        if L < .7: return MUTED
        if L < .88: return FAINT
        return FG
    c = HUE[f]
    if bgp:
        if L > .9: return mix(c, BG, .10)
        if L > .75: return mix(c, BG, .22)
        return c
    if bdp:
        if L > .75: return mix(c, BG, .35)
        return c
    return c

COL = re.compile(r'#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b')

def decl(prop, val):
    p = prop.strip().lower()
    if p in ('border-radius',):
        def rr(m):
            n = float(m.group(1)); return '%gpx' % (5 if 6 <= n <= 16 else 3 if 3 <= n < 6 else n if n < 3 else 999)
        return re.sub(r'(\d+(?:\.\d+)?)px', rr, val)
    if p.startswith('--'):
        return val
    if 'gradient' in val:
        return SOFT
    return COL.sub(lambda m: remap(m.group(0), p), val)

def rule(sel, body):
    parts = [x for x in re.split(r';(?![^(]*\))', body)]
    out = []; solid = False
    for d in parts:
        if ':' not in d: out.append(d); continue
        k, v = d.split(':', 1); nv = decl(k, v)
        if k.strip().startswith('background') and 'var(--ink)' in nv: nv = nv.replace('var(--ink)', 'var(--accent)')
        if k.strip().startswith('background') and (nv.strip().split() or [''])[0] in list(HUE.values()) + ['var(--blue)', 'var(--accent)', 'var(--green)']: solid = True
        out.append(k + ':' + nv)
    if solid:  # 实色底上的白字改深色
        out = [re.sub(r'^(\s*color\s*:\s*)(#fff\b|#ffffff\b|white|var\(--card\)|var\(--bg\))', r'\g<1>' + INK, d) if d.strip().startswith('color') else d for d in out]
    return sel + '{' + ';'.join(out) + '}'

def css(s):
    s = re.sub(r':root\{[^}]*\}', '', s, count=1)
    return re.sub(r'([^{}]+)\{([^{}]*)\}', lambda m: rule(m.group(1), m.group(2)), s)

ROOT = (':root{--bg:%s;--card:%s;--ink:%s;--mute:%s;--line:%s;--blue:%s;--green:#c9f650;--amber:#d4bd8d;--nav:%s;--navh:60px;'
        '--surface:%s;--soft:%s;--hair:%s;--fg:%s;--accent:%s;--accink:%s;--red:#fc8c85;--tint:#232e1a;--rad:5px;color-scheme:dark}' % (BG, SURF, FG, MUTED, HAIR, ACC, BG, SURF, SOFT, HAIR, FG, ACC, INK))

PULSE = r'''
/* —— 全球雷达（buhuole pulse）专属 —— */
@font-face{font-family:Inter;src:url(fonts/inter.woff2) format("woff2");font-weight:100 900;font-display:swap}
@font-face{font-family:Grotesk;src:url(fonts/space.woff2) format("woff2");font-weight:300 700;font-display:swap}
html{-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
body{font:14px/1.55 Inter,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;background:var(--bg);color:var(--fg)}
h1,h2,h3,.brand,.stat b,.q h3 b{font-family:Grotesk,Inter,"PingFang SC","Microsoft YaHei",sans-serif}
::selection{background:var(--accent);color:var(--accink)}
*{scrollbar-width:none;-ms-overflow-style:none}
*::-webkit-scrollbar{display:none;width:0;height:0}
html{scrollbar-width:auto;scrollbar-color:auto}@supports (-moz-appearance:none){html{scrollbar-width:thin;scrollbar-color:#3d4648 var(--bg)}}html::-webkit-scrollbar-button{display:none;width:0;height:0}html::-webkit-scrollbar-corner{background:var(--bg)}html::-webkit-scrollbar{display:block;width:10px;height:10px}html::-webkit-scrollbar-track{background:var(--bg);border:0;box-shadow:none}html::-webkit-scrollbar-thumb{background:#3d4648;border-radius:6px;border:2px solid var(--bg)}html::-webkit-scrollbar-thumb:hover{background:#5a6568}
header{background:var(--bg);box-shadow:none;border-bottom:1px solid var(--hair);height:var(--navh)}
header .brand{font-size:21px;font-weight:760;letter-spacing:-.04em;color:var(--fg);display:flex;align-items:center;gap:8px}
header .brand:before{content:"";width:22px;height:18px;flex:none;background:linear-gradient(var(--accent),var(--accent)) 0 100%/5px 40% no-repeat,linear-gradient(var(--accent),var(--accent)) 8px 100%/5px 70% no-repeat,linear-gradient(var(--accent),var(--accent)) 16px 100%/5px 100% no-repeat;transform:skew(-8deg)}
nav{gap:clamp(6px,1.4vw,26px)}
nav a,.ddb{color:#bdc5c5;background:none!important;border-radius:0;padding:0 4px;height:100%;font-weight:550;position:relative}
nav a:hover,.ddb:hover,.dd.open .ddb{color:var(--accent)}
nav a.on,.ddb.on{color:var(--accent);font-weight:750}
nav a.on:after,.ddb.on:after{content:"";position:absolute;left:0;right:0;bottom:-1px;height:3px;background:currentColor}
.dd .menu{background:var(--surface);border:1px solid var(--hair);border-radius:5px;box-shadow:0 14px 40px rgba(0,0,0,.55)}
.dd .menu a{height:auto;padding:9px 12px}.dd .menu a:hover{background:var(--tint)}
.dd .menu a.on:after{display:none}
header .when{font-family:Consolas,"SFMono-Regular",monospace;color:var(--mute)}
.rf{background:var(--accent);color:var(--accink);border:0;font-weight:700;border-radius:5px;padding:7px 14px}.rf:hover{background:var(--accent);color:var(--accink);filter:brightness(.94);box-shadow:0 4px 12px rgba(208,250,72,.16)}
h2{font-size:22px;font-weight:700;letter-spacing:-.01em}
.card,.stat,.q,.tgc,.tbl,.exp,.step,.note,.empty{background:var(--surface);border-color:var(--hair);box-shadow:none}
.stat b{font-size:44px;font-weight:600;letter-spacing:-.04em;line-height:1.05}
.q{border-top-width:1px;border-left:3px solid}.q1{border-left-color:#fc8c85}.q2{border-left-color:var(--accent)}.q3{border-left-color:#d4bd8d}.q4{border-left-color:#4a5456}
.q.sel{box-shadow:0 0 0 1px var(--accent)}
.q h3 b{font-size:30px;font-weight:600;color:var(--fg)}
.qt{border-radius:2px;color:var(--accink);font-weight:650}
.qt.q4{color:var(--fg)}
th,.exp th,.gh{background:var(--soft);color:var(--mute);font-weight:550;font-size:13px}
td,th{border-bottom-color:var(--hair)}
tr:hover td{background:#141b1c}
a{color:var(--accent)}
td a,.card a,.meta a{color:var(--fg);text-decoration:underline;text-decoration-color:#4a5456;text-underline-offset:3px}td a:hover,.card a:hover,.meta a:hover{color:var(--accent);text-decoration-color:currentColor}
time,.mono,code,.when{font-family:Consolas,"SFMono-Regular",monospace}
code{background:var(--soft);border:1px solid var(--hair);border-radius:3px;padding:0 5px;color:#c4cdcb}
.tabs{gap:clamp(14px,2.2vw,34px);border-bottom:1px solid var(--hair);margin-bottom:12px}
.tab,.tab:hover{background:transparent;border:0;border-bottom:2px solid transparent;border-radius:0;color:#aab4b2;padding:0 4px;height:44px}
.tab.on,.tab:hover{color:var(--accent);border-bottom-color:currentColor;background:transparent}
.tab .n,.tab.on .n{color:inherit;opacity:.75;font-family:Inter,sans-serif}
.tab.add{border:0;border-bottom:2px solid transparent;color:var(--mute)}.tab.add.on{color:var(--accent);border-bottom-color:currentColor}
.tab.over{box-shadow:none;background:var(--tint);transform:none}
.tb{background:transparent;border:1px solid #343d40;color:var(--fg);border-radius:5px}
.tb:hover{border-color:var(--accent);color:var(--accent)}
.tb.pri{background:var(--accent);border-color:var(--accent);color:var(--accink);font-weight:650}
input,select,textarea{background:transparent;color:var(--fg);border:1px solid #343d40;border-radius:5px;color-scheme:dark}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--accent)}
.tk{background:transparent;border-radius:0;border-bottom:1px solid var(--hair)}.tk+.tk{border-top-color:transparent}.tk:hover{background:#141b1c;border-color:transparent;border-bottom-color:var(--hair)}
.tk.man{box-shadow:inset 3px 0 0 var(--accent)}
.you{background:transparent;border:0;color:#fc8c85;padding:0;font-weight:600}
.you:before,.tk .fn:before{content:"";display:inline-block;width:6px;height:6px;border-radius:1px;background:currentColor;margin:0 5px 1px 6px;vertical-align:middle}
.tk .fn{background:transparent;border:0;color:#c9f650;font-weight:600;padding:0}
.tk .ed{background:transparent;border-color:#4a3f7a;color:#b7a8ff}
.tag{border-radius:2px;background:transparent!important}
.hero{background:var(--surface);border:1px solid var(--hair);border-left:3px solid var(--accent);color:var(--fg)}
.hero p{color:var(--mute)}
.note{border-left:3px solid #d4bd8d}
.rf.lo{background:transparent;color:var(--fg);border:1px solid #343d40;font-weight:550}.rf.lo:hover{color:var(--accent);border-color:var(--accent);box-shadow:none;filter:none}
.ag-tabs .tab.on{background:transparent;color:var(--accent);border-color:transparent;border-bottom-color:currentColor}.ag-tabs .tab.on .n{color:inherit}
@media(max-width:640px){header .brand{font-size:17px}header .brand:before{width:18px;height:15px}}

/* —— v2：按官方抓包 base.css + themes.css(pulse) 精确对齐 —— */
header{height:68px;min-height:68px;padding:0 max(3.7vw,calc((100% - 1580px)/2));gap:24px}
header .brand{font-size:23px;font-weight:760;letter-spacing:-.07em;line-height:1;gap:7px}
header .brand:before{display:none}
header .brand .mark{width:31px;height:30px;color:var(--accent);flex:none}
header .brand small{font:500 14px Grotesk,sans-serif;letter-spacing:-.025em;color:var(--mute);margin:4px 0 0 7px;padding-left:14px;border-left:1px solid #464f4d;align-self:center}
header nav{gap:clamp(16px,2.1vw,42px);margin-left:2vw;margin-right:auto;align-self:stretch;height:100%}
nav a,.ddb{font-size:14px;color:#bdc5c5;font-weight:500;display:flex;align-items:center}
nav a b{font-weight:inherit}
nav a.on,.ddb.on{font-weight:500}
header .when{display:inline-flex;align-items:center;gap:6px;font:12px Inter,sans-serif;color:var(--mute);white-space:nowrap}
header .when svg{flex:none}
.rf{height:36px;padding:0 17px;border-radius:5px;font-size:14px;font-weight:700;display:inline-flex;align-items:center;gap:6px}
.rf.lo{height:36px;background:transparent;border:1px solid #343d40;font-weight:550}
main{width:min(1580px,100% - 2 * 3.7vw);margin:auto;padding-left:0;padding-right:0;max-width:none}
main>section>h2:first-child,.ag-head h2{font-family:Grotesk,Inter,"PingFang SC","Microsoft YaHei",sans-serif;font-size:clamp(30px,2.6vw,42px);font-weight:700;letter-spacing:-.038em;line-height:1.24;padding-top:22px}
main>section>h2:first-child+.meta,main>section>h2:first-child+p,.ag-head .meta{margin-top:8px;color:var(--mute);font-size:14px}
.tabs{gap:38px;margin:12px 0 13px}
.tab,.tab:hover,.tab.on{height:49px;padding:0 5px;font-size:14px;font-weight:550}
.tab .n{font-size:13px;margin-left:5px}
th{height:40px;font-size:13px;font-weight:550;color:var(--mute);background:var(--soft);border:0}
th:first-child{border-radius:5px 0 0 0}th:last-child{border-radius:0 5px 0 0}
td{padding-top:14px;padding-bottom:14px;border-bottom:1px solid var(--hair)}
tr:hover td{background:color-mix(in srgb,#232e1a 50%,#0c1011)}
.ag-k,.tag,.badge{padding:0!important;border:0!important;border-radius:0;font-size:12px;font-weight:600;display:inline-flex;align-items:center;gap:7px}
.ag-k:before,.tag:before{content:"";width:6px;height:6px;border-radius:1px;background:currentColor;flex:none}
.ag-wrap{max-width:none}
.ag{background:transparent;border:0;border-radius:0}
.ar{min-height:44px;padding:0 18px;border-top:0;border-bottom:1px solid var(--hair);grid-template-columns:150px minmax(0,1fr) 110px 220px}
.ar:hover{background:color-mix(in srgb,#232e1a 50%,#0c1011)}
.ar .t{font-family:Consolas,"SFMono-Regular",monospace;font-size:13px}
.ar .k,.ar .k-window,.ar .k-manual,.ar .k-remind,.ar .k-once{background:transparent;padding:0;border-radius:0;display:inline-flex;align-items:center;gap:7px;font-weight:600}
.ar .k:before{content:"";width:6px;height:6px;border-radius:1px;background:currentColor}
.ar .s::before{border-radius:1px;width:6px;height:6px}
.ar-now{border-top:0}.ar-now span{border-radius:2px;color:#0c1011;font-family:Consolas,monospace}
.ag-st{border-radius:5px;background:transparent;border-color:#343d40}
@media(max-width:760px){.ar{grid-template-columns:64px minmax(0,1fr) auto;padding:12px 14px;min-height:0}}
@media(max-width:900px){.ddb{display:none!important}nav .ng{color:#5d6868!important}header{padding:0 14px;height:60px;min-height:60px}header nav{margin-left:8px}header .brand small{display:none}.tabs{gap:22px}}
@media(max-width:640px){header{gap:10px}header .brand{font-size:19px}header .brand .word{display:none}header .brand .mark{width:25px;height:24px}header nav{gap:16px;margin-left:0}header .when{display:none}.rf{padding:0 12px}}
'''

MARK = '<svg viewBox="0 0 40 34" fill="currentColor" class="mark" aria-hidden="true"><g transform="translate(3,1) skewX(-9)"><rect x="4" y="21" width="7" height="10" rx="1"/><rect x="14" y="14" width="7" height="17" rx="1"/><rect x="24" y="6" width="7" height="25" rx="1"/></g></svg>'
CLOCK = '<svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>'
INLINE = '--inline-fonts' in sys.argv

def flowsvg(s):
    # 流程图 SVG：属性里的颜色按 fill/stroke 换
    def att(m):
        k, v = m.group(1), m.group(2)
        return '%s="%s"' % (k, COL.sub(lambda c: remap(c.group(0), 'fill' if k == 'fill' and v.lower() in ('#fff', '#ffffff', '#f6f7f9') else ('color' if k == 'fill' else 'stroke')), v))
    s = s.replace('#15803d"', '#7fd6e0"').replace('#15803d;', '#7fd6e0;')
    return re.sub(r'<svg[\s\S]*?</svg>', lambda m: re.sub(r'\b(fill|stroke|stop-color)="([^"]*)"', att, m.group(0)), s)

def theme(html):
    m = re.search(r'<style>([\s\S]*?)</style>', html)
    new = ROOT + css(m.group(1)) + PULSE
    html = html[:m.start(1)] + new + html[m.end(1):]
    html = flowsvg(html)
    html = html.replace('<head>', '<head><meta name="theme-color" content="#0c1011">', 1)
    html = re.sub(r'<div class="brand">([^<]*)</div>', lambda m: '<div class="brand">' + MARK + '<span class="word">' + m.group(1).replace(' 机器全貌', '') + '</span><small>机器全貌 · ops.@@DOMAIN@@</small></div>', html, 1)
    html = re.sub(r'<div class="when">', '<div class="when">' + CLOCK, html, 1)
    if INLINE:
        import base64, os
        for n in ('inter', 'space'):
            p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fonts', n + '.woff2')
            if os.path.exists(p):
                html = html.replace('url(fonts/%s.woff2)' % n, 'url(data:font/woff2;base64,%s)' % base64.b64encode(open(p, 'rb').read()).decode())
    return html

if __name__ == '__main__':
    a=[x for x in sys.argv[1:] if not x.startswith('--')]
    open(a[1], 'w', encoding='utf-8').write(theme(open(a[0], encoding='utf-8').read()))
