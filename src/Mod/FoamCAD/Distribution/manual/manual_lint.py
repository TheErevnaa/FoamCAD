"""PLAN-033 lint: schema and page rules over the manual JSON and the built site.
usage: python manual_lint.py <content-repo> [--published-only]   exit 1 on any error"""
import argparse, json, os, re, sys
REQ = ['command', 'slug', 'state', 'class', 'where', 'operation', 'options', 'spec_hash', 'text', 'runs', 'agent', 'bugs', 'history']
STATES = {'Pending', 'Published', 'Blocked', 'Needs update', 'Retired'}
BANNED = [(re.compile(r'free\s*cad', re.I), 'base-product name'), (re.compile(r'[A-Za-z]:[\\/]Users[\\/]', re.I), 'personal path'),
          (re.compile(r'\bkiran\b|\baniso\b', re.I), 'personal name')]
def texts(e):
    t = e['text'].get('en', {}); out = [str(v) for k, v in t.items() if isinstance(v, str)] + [c['text'] for c in t.get('callouts', [])]
    for r in e['runs']: out += [s['say'] for s in r.get('steps', [])] + [c.get('alt', '') + ' ' + c.get('caption', '') for c in r.get('captures', [])]
    out += [(o.get('text') or {}).get('en', '') for o in e['options']]
    return out
def lint_entry(e, repo, terms):
    errs = []; sl = e.get('slug', '?')
    for k in REQ:
        if k not in e: errs.append(f'{sl}: missing key {k}')
    if errs: return errs
    if e['state'] not in STATES: errs.append(f'{sl}: bad state {e["state"]}')
    if e['state'] != 'Published': return errs
    t = e['text'].get('en', {})
    for k in ('what', 'when', 'before', 'result', 'cancel'):
        if not t.get(k): errs.append(f'{sl}: Published but text.{k} is empty')
    for c in e['text'].get('en', {}).get('callouts', []):
        if c.get('kind') not in ('note', 'tip', 'caution', 'important'): errs.append(f'{sl}: bad callout kind {c.get("kind")}')
    if len(e['text'].get('en', {}).get('callouts', [])) > 5: errs.append(f'{sl}: more than 5 callouts')
    if not e.get('verified'): errs.append(f'{sl}: Published but not verified')
    if not e['runs'] or not all(r.get('result', {}).get('passed') for r in e['runs']): errs.append(f'{sl}: Published but a run did not pass')
    for r in e['runs']:
        n = len(r.get('steps', []))
        if not r.get('grade'): errs.append(f'{sl}/{r.get("id")}: no grade checks')
        for c in r.get('captures', []):
            if not c.get('alt'): errs.append(f'{sl}: picture {c["file"]} has no alt text')
            if not (0 <= c['step'] < n): errs.append(f'{sl}: capture step {c["step"]} out of range')
            if not os.path.exists(os.path.join(repo, 'media', sl, c['file'])): errs.append(f'{sl}: picture file missing {c["file"]}')
    for o in e['options']:
        if o.get('shown_in') and not any(r['id'] == o['shown_in'] for r in e['runs']): errs.append(f'{sl}: option {o["name"]} shown_in unknown run')
        if not o.get('shown_in') and not (o.get('text') or {}).get('en') and not o.get('description'): errs.append(f'{sl}: option {o["name"]} has no description')
    if e['operation'] and not e['agent'].get('call'): errs.append(f'{sl}: operation without an agent call (record why in agent.note if not allowed)') if not e['agent'].get('note') else None
    VERBS = ('click', 'type', 'drag', 'press', 'select', 'open', 'hold', 'enter', 'choose', 'set', 'turn', 'move', 'double-click', 'right-click', 'check', 'clear', 'scroll', 'close', 'draw', 'pick', 'start', 'release', 'switch', 'expand', 'confirm', 'save', 'use', 'look', 'zoom', 'rotate', 'read', 'compare', 'add', 'remove', 'wait', 'run', 'rename', 'name', 'copy', 'paste', 'delete', 'repeat', 'finish', 'leave', 'review', 'tick', 'untick', 'toggle', 'keep', 'make', 'try', 'note', 'compare')
    for r in e['runs']:
        for st in r.get('steps', []):
            w = (st.get('say') or '').split(' ')[0].lower().strip(',.:')
            if not st.get('say'): errs.append(f'{sl}/{r.get("id")}: step without text')
            elif w not in VERBS and not st['say'].lower().startswith(('on the', 'in the', 'with ', 'after ', 'when ', 'if ', 'to ')): errs.append(f'{sl}/{r.get("id")}: step should start with a verb: {st["say"][:50]}')
            if re.search(r'\b(simply|just|easily|we)\b', st.get('say', ''), re.I): errs.append(f'{sl}: avoid filler in step: {st["say"][:50]}')
    for s in texts(e):
        for rx, what in BANNED:
            if rx.search(s): errs.append(f'{sl}: {what} in text: {s[:60]}')
        sq = re.sub(r'("[^"]*"|\u201c[^\u201d]*\u201d|\*\*[^*]*\*\*|<b>.*?</b>)', '', s)
        for bad, good in terms.get('avoid', {}).items():
            if re.search(r'\b' + re.escape(bad) + r'\b', sq, re.I): errs.append(f'{sl}: use "{good}" not "{bad}": {s[:60]}')
    return errs
def main():
    ap = argparse.ArgumentParser(); ap.add_argument('repo'); a = ap.parse_args(); repo = a.repo
    terms = json.load(open(os.path.join(repo, 'terms.json'))) if os.path.exists(os.path.join(repo, 'terms.json')) else {}
    errs = []; n = 0
    for f in sorted(os.listdir(os.path.join(repo, 'tools'))):
        e = json.load(open(os.path.join(repo, 'tools', f), encoding='utf-8')); n += 1; errs += lint_entry(e, repo, terms)
    for e in errs: print('ERROR', e)
    print(f'{n} entries, {len(errs)} errors'); sys.exit(1 if errs else 0)
if __name__ == '__main__': main()
