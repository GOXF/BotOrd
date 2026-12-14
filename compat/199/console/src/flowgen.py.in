"""AI 工作流表格流程图（Hark 2026-12-11）：读 /root/ops/workflow-flow.json 画 SVG，横向：行=谁做，列=步骤。
WORKFLOW.md 指纹和 json 里记的不一致 → 图上标「可能过时」，并经 ntfy 推一次（同一指纹只推一次）。只用标准库。"""
import json, html, hashlib, os, urllib.request, urllib.parse
F = '/root/ops/workflow-flow.json'; WF = '/root/ops/WORKFLOW.md'; MARK = '/root/infra-page/.wfflow-notified'
INK, MUTE, LINE, BG, AMB = '#1d2430', '#667085', '#e4e7ec', '#f6f7f9', '#b45309'
ACC = ['#b45309', '#2563eb', '#15803d']
e = html.escape

def svg(J):
    S = J['steps']; LANES = J['lanes']; N = len(S)
    LH, HH1, HH2, CW, LANEH, BW, BH = 96, 40, 30, 172, 132, 114, 66
    W = LH + CW * N; H = HH1 + HH2 + LANEH * len(LANES)
    o = [f'<svg class="wfsvg wfh" viewBox="0 0 {W} {H+2}" width="{W}" height="{H+2}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="AI 工作流表格流程图" font-family="Noto Sans SC, PingFang SC, Microsoft YaHei, sans-serif">',
         '<defs><marker id="wfah" markerWidth="9" markerHeight="9" refX="8" refY="4.5" orient="auto"><path d="M0,0 L9,4.5 L0,9 z" fill="#98a2b3"/></marker></defs>',
         f'<rect x="0" y="0" width="{LH}" height="{HH1+HH2}" fill="{BG}"/><text x="{LH/2}" y="{HH1-13}" text-anchor="middle" font-size="12" fill="{MUTE}">阶段 →</text><text x="{LH/2}" y="{HH1+HH2-10}" text-anchor="middle" font-size="12" fill="{MUTE}">步骤 →</text>']
    st = []
    for k, s in enumerate(S):
        if not st or st[-1][0] != s['stage']: st.append([s['stage'], k, k])
        else: st[-1][2] = k
    for n, (name, a, b) in enumerate(st):
        x = LH + CW * a; w = CW * (b - a + 1)
        o.append(f'<rect x="{x}" y="0" width="{w}" height="{HH1}" fill="{BG}"/>')
        o.append(f'<text x="{x+w/2}" y="{HH1/2+6}" text-anchor="middle" font-size="14" font-weight="600" fill="{INK}">{n+1}. {e(name)}</text>')
        o.append(f'<line x1="{x}" y1="0" x2="{x}" y2="{H}" stroke="{LINE}"/>')
    for k, s in enumerate(S):
        o.append(f'<text x="{LH+CW*k+CW/2}" y="{HH1+HH2/2+5}" text-anchor="middle" font-size="12" fill="{MUTE}">{s["no"]}</text>')
    o.append(f'<line x1="0" y1="{HH1}" x2="{W}" y2="{HH1}" stroke="{LINE}"/>')
    for i, l in enumerate(LANES):
        y = HH1 + HH2 + LANEH * i
        o.append(f'<rect x="0" y="{y}" width="{LH}" height="{LANEH}" fill="{BG}"/><rect x="{LH/2-10}" y="{y+LANEH/2-34}" width="20" height="3" rx="1.5" fill="{ACC[i%3]}"/>')
        ls = l.split(' / ')
        for j, t in enumerate(ls):
            o.append(f'<text x="{LH/2}" y="{y+LANEH/2+6+(j-(len(ls)-1)/2)*20}" text-anchor="middle" font-size="14" font-weight="600" fill="{INK}">{e(t)}</text>')
        o.append(f'<line x1="0" y1="{y}" x2="{W}" y2="{y}" stroke="{LINE}"/>')
    o.append(f'<line x1="{LH}" y1="0" x2="{LH}" y2="{H}" stroke="{LINE}"/><rect x="0.5" y="0.5" width="{W-1}" height="{H}" fill="none" stroke="{LINE}"/>')
    cen = lambda k: (LH + CW * k + CW / 2, HH1 + HH2 + LANEH * S[k]['lane'] + LANEH / 2 - 10)
    for k in range(N - 1):
        if S[k].get('no_next'): continue
        x1, y1 = cen(k); x2, y2 = cen(k + 1); xr = x1 + BW / 2; xl = x2 - BW / 2
        if y1 == y2: d = f'M{xr},{y1} L{xl-2},{y2}'
        else: xm = (xr + xl) / 2; d = f'M{xr},{y1} L{xm},{y1} L{xm},{y2} L{xl-2},{y2}'
        o.append(f'<path d="{d}" fill="none" stroke="#98a2b3" stroke-width="1.2" marker-end="url(#wfah)"/>')
        if S[k].get('next_label'):
            o.append(f'<text x="{xr+3}" y="{y1-5}" font-size="11" fill="{MUTE}">{e(S[k]["next_label"])}</text>')
    for k, s in enumerate(S):
        cx, cy = cen(k); x = cx - BW / 2; y = cy - BH / 2; dec = s.get('decide')
        if dec:
            o.append(f'<polygon points="{cx},{y-6} {x+BW},{cy} {cx},{y+BH+6} {x},{cy}" fill="{BG}" stroke="#d0d5dd" stroke-width="1.2"/>')
        else:
            o.append(f'<rect x="{x}" y="{y}" width="{BW}" height="{BH}" rx="8" fill="#fff" stroke="#d0d5dd" stroke-width="1.2"/><rect x="{x+1}" y="{y+12}" width="3" height="{BH-24}" rx="1.5" fill="{ACC[s["lane"]%3]}"/>')
        ls = s['text'].split('\n')
        for i, l in enumerate(ls):
            o.append(f'<text x="{cx}" y="{cy+5+(i-(len(ls)-1)/2)*17}" text-anchor="middle" font-size="13" fill="{INK}">{e(l)}</text>')
        if s.get('jump'):
            jl = s['jump'].split('\n')
            for i, l in enumerate(jl):
                o.append(f'<text x="{cx}" y="{y+BH+(24 if dec else 18)+i*15}" text-anchor="middle" font-size="11.5" fill="{AMB}">{e(l)}</text>')
    o.append('</svg>')
    return '\n'.join(o)

def svg_sync(Y):
    L = Y['lanes']; I = Y['items']; N = len(I)
    LH, HH, CW, LANEH, BW, BH = 96, 40, 190, 96, 132, 54
    W = LH + CW * N; H = HH + LANEH * len(L)
    o = [f'<svg class="wfsvg wfh" viewBox="0 0 {W} {H+2}" width="{W}" height="{H+2}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="同步与多端备份" font-family="Noto Sans SC, PingFang SC, Microsoft YaHei, sans-serif">',
         '<defs><marker id="wfah2" markerWidth="9" markerHeight="9" refX="8" refY="4.5" orient="auto"><path d="M0,0 L9,4.5 L0,9 z" fill="#98a2b3"/></marker></defs>',
         f'<rect x="0" y="0" width="{W}" height="{HH}" fill="{BG}"/><text x="{LH/2}" y="{HH/2+5}" text-anchor="middle" font-size="12" fill="{MUTE}">什么时候 →</text>']
    for k, it in enumerate(I):
        x = LH + CW * k
        o.append(f'<text x="{x+CW/2}" y="{HH/2+5}" text-anchor="middle" font-size="13" font-weight="600" fill="{INK}">{e(it["time"])}</text>')
        if k: o.append(f'<line x1="{x}" y1="0" x2="{x}" y2="{H}" stroke="{LINE}"/>')
    for i, l in enumerate(L):
        y = HH + LANEH * i
        o.append(f'<rect x="0" y="{y}" width="{LH}" height="{LANEH}" fill="{BG}"/><line x1="0" y1="{y}" x2="{W}" y2="{y}" stroke="{LINE}"/>')
        ls = l.replace('（', '\n（').replace(' / ', '\n/ ').split('\n')
        for j, t in enumerate(ls):
            o.append(f'<text x="{LH/2}" y="{y+LANEH/2+5+(j-(len(ls)-1)/2)*17}" text-anchor="middle" font-size="{13 if j==0 else 11.5}" font-weight="{600 if j==0 else 400}" fill="{INK if j==0 else MUTE}">{e(t)}</text>')
    o.append(f'<line x1="{LH}" y1="0" x2="{LH}" y2="{H}" stroke="{LINE}"/><rect x="0.5" y="0.5" width="{W-1}" height="{H}" fill="none" stroke="{LINE}"/>')
    def box(cx, lane, text, solid=True):
        cy = HH + LANEH * lane + LANEH / 2; x = cx - BW / 2; y = cy - BH / 2
        o.append(f'<rect x="{x}" y="{y}" width="{BW}" height="{BH}" rx="8" fill="{"#fff" if solid else BG}" stroke="#d0d5dd" stroke-width="1.2"{"" if solid else " stroke-dasharray=\"4 3\""}/>')
        ls = text.split('\n')
        for i, t in enumerate(ls):
            o.append(f'<text x="{cx}" y="{cy+5+(i-(len(ls)-1)/2)*16}" text-anchor="middle" font-size="12.5" fill="{INK}">{e(t)}</text>')
        return cy
    for k, it in enumerate(I):
        cx = LH + CW * k + CW / 2
        y1 = box(cx, it['from'], it['a'])
        if it['to'] != it['from'] and it.get('b'):
            y2 = box(cx, it['to'], it['b'], solid=False)
            d = 1 if y2 > y1 else -1
            o.append(f'<path d="M{cx},{y1+d*BH/2} L{cx},{y2-d*(BH/2+2)}" fill="none" stroke="#98a2b3" stroke-width="1.2" marker-end="url(#wfah2)"/>')
    o.append('</svg>')
    return '\n'.join(o)

def wf_sha():
    return hashlib.sha256(open(WF, 'rb').read()).hexdigest()[:12]

def notify_once(cur):
    try:
        if os.path.exists(MARK) and open(MARK).read().strip() == cur: return
        c = dict(l.strip().split('=', 1) for l in open('/root/keys/ntfy.env') if '=' in l)
        qs = urllib.parse.urlencode({'title': 'AI 工作流流程图可能过时', 'tags': 'warning', 'click': 'https://ops.@@DOMAIN@@/#workflow'})
        r = urllib.request.Request('http://127.0.0.1:2586/' + c['NTFY_TOPIC'] + '?' + qs,
            data='WORKFLOW.md 改过了，但流程图数据（/root/ops/workflow-flow.json）还没跟着改。让 AI 同步一下步骤。'.encode('utf-8'),
            headers={'Authorization': 'Bearer ' + c['NTFY_TOKEN']}, method='POST')
        with urllib.request.urlopen(r, timeout=20) as x:
            if x.status == 200: open(MARK, 'w').write(cur)
    except Exception: pass

def block(push=True):
    J = json.load(open(F, encoding='utf-8'))
    cur = wf_sha(); stale = J.get('workflow_sha') != cur
    if stale and push: notify_once(cur)
    warn = ('<div class="wfc2-stale">⚠ 流程图可能过时：工作流文档 %s 改过，步骤还没同步（图里记的版本 %s）。</div>' % (cur, e(J.get('workflow_sha') or '无'))) if stale else ''
    out = warn + svg(J)
    if J.get('sync'):
        out += '<div class="wfc2-sub"><b>同步与多端备份</b><span>后台自动跑，不用你管。实线框＝从哪来，虚线框＝存到哪。</span></div>' + svg_sync(J['sync'])
    return out

if __name__ == '__main__':
    import sys; print(block(push=False) if '--print' in sys.argv else wf_sha())
