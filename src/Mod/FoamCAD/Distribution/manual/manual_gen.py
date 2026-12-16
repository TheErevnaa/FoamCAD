"""PLAN-033 generator: manual JSON -> static HTML site. Incremental: a page is written only when its content changed.
usage: python manual_gen.py <content-repo> [--survey survey.json] [--selftest]"""
import argparse, hashlib, html, json, os, shutil, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
E = lambda s: html.escape(str(s if s is not None else ''), quote=True)
human = lambda s: str(s).replace('_', ' ')
CL = {'V': 'Value tool', 'M': 'Model tool', 'S': 'Drawing tool', 'F': 'File or dialog tool', 'D': 'Display or view tool', 'P': 'Panel, mode or list'}
STATE_PILL = {'Published': 'ok', 'Pending': 'warn', 'Needs update': 'warn', 'Blocked': 'warn', 'Retired': 'warn'}

class Site:
    def __init__(self, repo):
        self.repo = repo; self.out = os.path.join(repo, 'site'); self.written = 0; self.kept = 0
        hp = os.path.join(self.out, '.hashes.json'); self.hashes = json.load(open(hp)) if os.path.exists(hp) else {}
    def put(self, rel, text):
        p = os.path.join(self.out, rel); hsh = hashlib.sha1(text.encode()).hexdigest()
        if self.hashes.get(rel) == hsh and os.path.exists(p): self.kept += 1; return
        os.makedirs(os.path.dirname(p), exist_ok=True); open(p, 'w', encoding='utf-8', newline='\n').write(text); self.hashes[rel] = hsh; self.written += 1
    def save(self):
        json.dump(self.hashes, open(os.path.join(self.out, '.hashes.json'), 'w'), indent=0, sort_keys=True)

def agent_html(e):
    ag = e.get('agent') or {}; call = ag.get('call')
    if call:
        op = call.get('operation') or e['operation']
        return (f'<p>Operation <code>{E(op)}</code>.</p>' if op else '') + (f'<p>{E(ag["note"])}</p>' if ag.get('note') else '') + f'<pre><code>{E(json.dumps(call, indent=1))}</code></pre>'
    if e['operation']: return f'<p>Operation <code>{E(e["operation"])}</code>.</p><p class="pending">The verified call comes from the run.</p>'
    return f'<p>{E(ag.get("note") or "No operation: not used through the agent interface.")}</p>'

def ic(root, k, c=''): return f'<img class="ic {c}" src="{root}icons/{E(k)}.svg" alt="" loading="lazy">' if k else ''

def shell(root, title, tab, body, side='', toc='', M=None):
    tabs = ''.join(f'<a class="{"on" if t["tab"] == tab else ""}" href="{root}tab/{E(t["tab"])}.html">{E(t["tab"])}</a>' for t in M['tabs'])
    tabs += f'<a class="{"on" if tab == "_o" else ""}" href="{root}options.html">Options index</a>'
    wide = '' if side or toc else ' wide'
    return f'''<!DOCTYPE html>
<html lang="en" data-root="{root}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)} - FoamCAD manual</title><link rel="stylesheet" href="{root}assets/manual.css"></head><body>
<header class="top"><div class="bar"><a class="brand" href="{root}index.html">FoamCAD <small>manual {E(M['current']['version'])}</small></a>
<div class="search"><input id="q" type="search" placeholder="Search tools, options and tasks…  (press / )" autocomplete="off"><span class="hint">/</span><div class="res" id="res" hidden></div></div></div>
<div class="tabs">{tabs}</div></header>
<div class="layout{wide}"><nav class="side">{side}</nav><main>{body}</main><aside class="toc">{toc}</aside></div>
<script src="{root}assets/manual_search.js"></script><script src="{root}assets/manual_ui.js"></script></body></html>'''

def build(repo, survey):
    M = json.load(open(os.path.join(repo, 'manual.json'), encoding='utf-8'))
    ents = [json.load(open(os.path.join(repo, 'tools', f), encoding='utf-8')) for f in sorted(os.listdir(os.path.join(repo, 'tools')))]
    ents = [e for e in ents if e['state'] != 'Retired' or True]
    by = {e['slug']: e for e in ents}; S = Site(repo)
    for f in ('manual.css', 'manual_search.js', 'manual_ui.js'):
        S.put('assets/' + f, open(os.path.join(HERE, f), encoding='utf-8').read())
    if survey and os.path.exists(survey):
        sv = json.load(open(survey, encoding='utf-8')); os.makedirs(os.path.join(S.out, 'icons'), exist_ok=True)
        for k, v in sv['icons'].items():
            if v['path']:
                d = os.path.join(S.out, 'icons', k + '.svg')
                if not os.path.exists(d): shutil.copyfile(v['path'], d)
    md = os.path.join(repo, 'media')
    if os.path.isdir(md):
        for sl in os.listdir(md):
            for f in os.listdir(os.path.join(md, sl)):
                src = os.path.join(md, sl, f); dst = os.path.join(S.out, 'media', sl, f)
                if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
                    os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copyfile(src, dst)
    tabs = [t['tab'] for t in M['tabs']]; groups = {t['tab']: t['groups'] for t in M['tabs']}
    def in_group(tab, g): return [e for e in ents if any(w['tab'] == tab and w['group'] == g for w in e['where'])]
    num = {}
    for ti, tab in enumerate(tabs):
        for gi, g in enumerate(groups[tab]):
            k = 0
            for e in in_group(tab, g):
                if e['slug'] not in num and e['where'][0]['tab'] == tab and e['where'][0]['group'] == g: k += 1; num[e['slug']] = f'{ti+1}.{gi+1}.{k}'
    for e in ents: num.setdefault(e['slug'], '0')
    def sidenav(root, tab, cur):
        h = f'<h4>{E(tab)}</h4>'
        # PLAN-035 A1 / BUG-4728: a tool only in the model tree's menu ('Model tree') is on no ribbon tab
        for gi, g in enumerate(groups.get(tab, ())):
            h += f'<div class="grp">{tabs.index(tab)+1}.{gi+1} {E(g)}</div>' + ''.join(f'<a class="{"on" if x["slug"] == cur else ""}" href="{root}tool/{x["slug"]}.html">{ic(root, x["icon"])}{E(x["where"][0]["label"] if x["where"][0]["tab"] == tab else x["where"][0]["label"])}</a>' for x in in_group(tab, g))
        return h
    # ---- tool pages
    for e in ents:
        root = '../'; w = e['where'][0]; n = num[e['slug']]; tx = e['text'].get('en', {})
        grp = in_group(w['tab'], w['group']); i = next((j for j, x in enumerate(grp) if x['slug'] == e['slug']), 0)
        sib = [x for x in grp if x['slug'] != e['slug']][:8]
        others = e['where'][1:]
        def pend(t): return f'<p class="pending">{t}</p>'
        def render_run(run, fig_prefix):
            out = '<ol class="steps">'; caps = {}
            for c in run.get('captures', []): caps.setdefault(c['step'], []).append(c)
            for si, st in enumerate(run['steps']):
                out += f'<li>{E(st["say"])}'
                for c in caps.get(si, []):
                    out += f'<figure class="fig"><img src="../media/{E(e["slug"])}/{E(c["file"])}" alt="{E(c.get("alt", ""))}" loading="lazy"><figcaption>Figure {fig_prefix}-{si+1}. {E(c.get("caption", c.get("alt", "")))}</figcaption></figure>'
                out += '</li>'
            return out + '</ol>'
        run = e['runs'][0] if e['runs'] else None
        steps = ''
        if run and run.get('result', {}).get('passed'):
            steps = render_run(run, n)
        else:
            steps = f'<figure class="fig"><div class="ph">Figure {n}-1: pictures come from the real run (not made yet)</div></figure>' + pend('Steps are written from a graded run in the application.')
            if run and run.get('steps'): steps += f'<h3>Failed run (kept as evidence)</h3>' + render_run(run, n)
        variations = ''.join(f'<h3>{E(r.get("title") or r["id"])}</h3>' + render_run(r, f'{n}.{ri+1}') for ri, r in enumerate(e['runs'][1:], 1) if r.get('steps'))
        opts_shown = {o.get('name') for o in e.get('options', []) if o.get('shown_in')}
        if e['options']:
            rows = ''.join(f'<tr id="opt-{E(o["name"])}"><td><code>{E(human(o["name"]))}</code></td><td>{E(o["unit"] or "—")}</td><td>{E(o["default"] or "—")}</td><td>{"yes" if o["required"] else "no"}</td><td>{E((o.get("text", {}).get("en") or o["description"]) or "")}</td><td>{"shown" if o.get("shown_in") else "described only"}</td></tr>' for o in e['options'])
            opts = f'<table><caption>Table {n}-1: Options of {E(w["label"])}</caption><tr><th>Option</th><th>Unit</th><th>Default</th><th>Required</th><th>What it changes</th><th>In the steps</th></tr>{rows}</table>'
        else: opts = pend('This tool declares no options.' if e['operation'] else 'This tool has no operation behind it; its options are read from the window during the run.')
        verified = f'{E(e["verified"]["version"])} (revision {E(e["verified"]["revision"])}, {E(e["verified"]["date"])})' if e.get('verified') else '<span class="pill warn">not yet run</span>'
        sections = [('What it does', tx.get('what') and f'<p>{E(tx["what"])}</p>' or (f'<p>{E(e["tooltip"])}</p>' if e['tooltip'] else '') + pend('Written from the run.')),
            ('When to use it', f'<p>{E(tx["when"])}</p>' if tx.get('when') else pend('Written from the run.')),
            ('Before you start', f'<p>{E(tx["before"])}</p>' if tx.get('before') else pend('From the run: what must exist or be selected.')),
            ('Steps', steps), ('Options', opts),
            ('Result and variations', (f'<p>{E(tx["result"])}</p>' if tx.get('result') else pend('From the run: the final picture and what changed.')) + variations),
            ('Cancel, undo and edit later', f'<p>{E(tx["cancel"])}</p>' if tx.get('cancel') else pend('From the run: Esc, Enter, undo, editing again.')),
            ('Tips and limits', ''.join(f'<div class="callout {c.get("kind","tip")}"><span class="lb">{E(c.get("kind","tip").title())}</span>{E(c["text"])}</div>' for c in tx.get('callouts', [])) or pend('From the run and the known issues.')),
            ('For agents', agent_html(e)),
            ('Related tools', ' &nbsp; '.join(f'<a href="{x["slug"]}.html">{ic(root, x["icon"])} {E(x["where"][0]["label"])}</a>' for x in sib) or '—')]
        body = f'<div class="crumbs"><a href="../index.html">Manual</a> › <a href="../tab/{E(w["tab"])}.html">{E(w["tab"])}</a> › {E(w["group"])}{" › " + E(w["parent"]) if w["parent"] else ""}</div>'
        body += f'<h1>{ic(root, e["icon"], "big")} <span class="num">{n}</span>{E(w["label"])}</h1>'
        body += f'<div class="meta"><b>Where</b><span>{"<br>".join(E(x["tab"]) + " › " + E(x["group"]) + (" › " + E(x["parent"]) if x["parent"] else "") for x in e["where"])}</span><b>Kind</b><span>{CL[e["class"]]}</span><b>Command</b><span><code>{E(e["command"])}</code></span><b>Operation</b><span>{"<code>" + E(e["operation"]) + "</code>" if e["operation"] else "none"}</span><b>State</b><span><span class="pill {STATE_PILL.get(e["state"], "")}">{E(e["state"])}</span></span><b>Verified on</b><span>{verified}</span></div>'
        if others: body += f'<div class="callout"><span class="lb">Note</span>This tool also appears in {", ".join(E(x["tab"]) + " › " + E(x["group"]) for x in others)}.</div>'
        toc = '<h4>On this page</h4>'
        for si, (t, c) in enumerate(sections):
            body += f'<h2 id="s{si}"><span class="num">{n}.{si+1}</span>{t}</h2>{c}'; toc += f'<a href="#s{si}">{t}</a>'
        body += '<div class="pn"><span>' + (f'<a href="{grp[i-1]["slug"]}.html">← {E(grp[i-1]["where"][0]["label"])}</a>' if i > 0 else '') + '</span><span>' + (f'<a href="{grp[i+1]["slug"]}.html">{E(grp[i+1]["where"][0]["label"])} →</a>' if i < len(grp) - 1 else '') + '</span></div>'
        S.put(f'tool/{e["slug"]}.html', shell(root, w['label'], w['tab'], body, sidenav(root, w['tab'], e['slug']), toc, M))
    # ---- tab pages
    for ti, tab in enumerate(tabs):
        root = '../'; rb = ''
        for g in groups[tab]:
            items = [x for x in in_group(tab, g) if any(p['tab'] == tab and p['group'] == g and not p['parent'] for p in x['where'])]
            subs = [x for x in in_group(tab, g) if x not in items]
            lab = lambda x: next(p['label'] for p in x['where'] if p['tab'] == tab and p['group'] == g)
            btn = lambda x, sm='': f'<a class="btn {sm}" href="../tool/{x["slug"]}.html">{ic(root, x["icon"])}<span>{E(lab(x))}</span></a>'
            rb += f'<div class="rg"><div class="rb">{"".join(btn(x) for x in items)}</div>' + (f'<details><summary>{len(subs)} more in drop-downs</summary><div class="rb">{"".join(btn(x, "sm") for x in subs)}</div></details>' if subs else '') + f'<div class="gl">{E(g)}</div></div>'
        body = f'<div class="crumbs"><a href="../index.html">Manual</a> › {E(tab)}</div><h1><span class="num">{ti+1}</span>{E(tab)} tab</h1><div class="ribbon">{rb}</div>'
        toc = '<h4>On this page</h4>'
        for gi, g in enumerate(groups[tab]):
            body += f'<h2 id="g{gi}"><span class="num">{ti+1}.{gi+1}</span>{E(g)}</h2><ul>' + ''.join(f'<li><a href="../tool/{x["slug"]}.html">{ic(root, x["icon"])} {E(x["where"][0]["label"])}</a>{" - " + E(x["tooltip"]) if x["tooltip"] else ""}</li>' for x in in_group(tab, g)) + '</ul>'
            toc += f'<a href="#g{gi}">{E(g)}</a>'
        S.put(f'tab/{tab}.html', shell(root, tab + ' tab', tab, body, sidenav(root, tab, ''), toc, M))
    # ---- search index, options index, home
    opts = {}; tools = []
    for e in ents:
        w = e['where'][0]
        tools.append(dict(s=e['slug'], l=w['label'], n=' '.join(x['label'] for x in e['where'][1:]), tab=w['tab'], g=w['group'], i=e['icon'], t=e['tooltip'], k=e['keywords'],
                          w=' '.join(filter(None, [e['text'].get('en', {}).get('what'), e['text'].get('en', {}).get('when')])), o=[[o['name'], o['description']] for o in e['options']]))
        for o in e['options']: opts.setdefault(o['name'], []).append(e['slug'])
    S.put('assets/search-index.json', json.dumps(dict(tools=tools, options=opts), separators=(',', ':')))
    rows = ''.join(f'<tr data-o="{E(human(n).lower())}"><td><code>{E(human(n))}</code></td><td>' + ', '.join(f'<a href="tool/{s}.html#opt-{E(n)}">{E(by[s]["where"][0]["label"])}</a>' for s in sorted(set(ts))) + '</td></tr>' for n, ts in sorted(opts.items()))
    S.put('options.html', shell('', 'Options index', '_o', f'<h1>Options index</h1><p>{len(opts)} option names, with the tools that have each.</p><input id="of" placeholder="filter options…" style="padding:6px 10px;width:300px"><table id="ol"><tr><th>Option</th><th>Tools</th></tr>{rows}</table>', '', '', M))
    states = {}
    for e in ents: states[e['state']] = states.get(e['state'], 0) + 1
    home = f'<h1>FoamCAD manual</h1><p>Every tool on the ribbon, one page each, arranged by ribbon tab. Version {E(M["current"]["version"])}, revision {E(M["current"]["revision"])}.</p><div class="tiles"><div class="tile"><b>{len(ents)}</b>tools</div><div class="tile"><b>{states.get("Published", 0)}</b>pages with a verified run</div><div class="tile"><b>{len(tabs)}</b>tabs</div><div class="tile"><b>{len(opts)}</b>option names</div></div><h2>Tabs</h2><ul>' + ''.join(f'<li><a href="tab/{E(t)}.html">{E(t)}</a></li>' for t in tabs) + '</ul>'
    S.put('index.html', shell('', 'Home', '', home, '', '', M))
    S.save(); print(f'pages written {S.written}, unchanged {S.kept}'); return by, tools, opts

def selftest(repo, tools, opts):
    """Search test (plan section 7): name finds the tool first; option names find every tool having it; everyday words find the expected tool."""
    idx = os.path.join(repo, 'site', 'assets', 'search-index.json'); js = os.path.join(HERE, 'manual_search.js')
    cases = json.load(open(os.path.join(repo, 'search_cases.json'))) if os.path.exists(os.path.join(repo, 'search_cases.json')) else []
    prog = '''const S=require(%s),ix=JSON.parse(require("fs").readFileSync(%s,"utf8")),cs=JSON.parse(%s);const bad=[];
for(const t of ix.tools){const r=S.search(ix,t.l).tools;if(!r.slice(0,3).some(x=>x.s===t.s)&&r.length&&r[0].l.toLowerCase()!==t.l.toLowerCase())bad.push(["name",t.l,r[0]&&r[0].l]);if(!r.some(x=>x.s===t.s))bad.push(["name-missing",t.l])}
for(const [o,ts] of Object.entries(ix.options)){const r=S.search(ix,o.replace(/_/g," "));const got=new Set(r.options.filter(x=>x.name===o).flatMap(x=>x.tools));for(const s of ts)if(!got.has(s)){bad.push(["option",o,s]);break}}
for(const c of cs){const r=S.search(ix,c[0]).tools.slice(0,5).map(x=>x.s);if(!r.includes(c[1]))bad.push(["word",c[0],c[1],r])}
console.log(JSON.stringify({tools:ix.tools.length,options:Object.keys(ix.options).length,words:cs.length,failures:bad.length,sample:bad.slice(0,15)}));process.exit(bad.length?1:0)''' % (json.dumps(js), json.dumps(idx), json.dumps(json.dumps(cases)))
    return subprocess.run(['node', '-e', prog]).returncode

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('repo'); ap.add_argument('--survey', default=None); ap.add_argument('--selftest', action='store_true'); a = ap.parse_args()
    by, tools, opts = build(a.repo, a.survey or os.path.join(a.repo, 'survey.json'))
    if a.selftest: sys.exit(selftest(a.repo, tools, opts))
