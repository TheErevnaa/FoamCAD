"""PLAN-033 incremental update: survey -> manual JSON entries.
Creates the entry for a new tool, rewrites only the spec slice of a changed tool (keeps runs and text),
marks removed tools Retired, never touches an unchanged one. Writes manual.json, tools/*.json, changes.json.
usage: python manual_update.py <content-repo> [--survey survey.json] [--version 1.1.5] [--revision <sha>]"""
import argparse, datetime, hashlib, json, os, re, subprocess, sys

def slug(a): return re.sub(r'[^A-Za-z0-9_.-]+', '_', a)
def plain_default(text):
    """The survey's repr of a default as the page shows it: 'solid' and \"'solid'\" read solid (BUG-4731)."""
    text = (text or '').strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1]
    if text in ("'None'", 'None'):
        return ''
    return text[1:-1] if len(text) >= 2 and text[0] == text[-1] == "'" else text


def h(o): return hashlib.sha1(json.dumps(o, sort_keys=True, default=str).encode()).hexdigest()[:12]

def pclass(c, params):
    act, fac, pl = c['action'], c['facade'], c['places'][0]
    lab = pl['label'].lower()
    if act.startswith(('Sketcher_', 'Draft_')) or pl['tab'] in ('Drawing', 'Drafting') or fac.startswith(('DRAWING.', 'DRAFT.', 'SKETCH.')): return 'S'
    if pl['tab'] == 'File' or fac.startswith(('DOC.IMPORT', 'DOC.EXPORT', 'PUB.')) or re.search(r'\b(import|export|open|save|print|pack|publish)\b', lab): return 'F'
    if act.startswith(('ui:', 'wb:')) or re.search(r'panel|browser|options|recent|mode\b|structure|dock', lab): return 'P'
    if pl['tab'] == 'Display' or fac.startswith(('UI.', 'CAD.SCENE', 'CAD.VISIBILITY', 'CAD.VIEW')) or act.startswith('Std_'): return 'D'
    names = [p['name'] for p in params.get(fac, [])]
    if any(re.search(r'distance|radius|angle|offset|length|width|height|thickness|depth', n) for n in names) and pl['tab'] in ('Design', 'Surface'): return 'V'
    return 'M'

def spec_slice(c, params):
    return dict(
        where=[dict(tab=p['tab'], group=p['group'], parent=p['parent'] or '', label=p['label'], icon=p['icon']) for p in c['places']],
        operation=c['facade'], status=c['status'], tooltip=c['tool_tip'] or '', menu_text=c['menu_text'] or '', keywords=c['keywords'] or '',
        icon=(c['icons'] or [''])[0],
        options=[dict(name=q['name'], unit=q['unit'], default=plain_default(q['default']), required=bool(q['required']),
                      description=q['description'] or '') for q in params.get(c['facade'], [])])

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('repo'); ap.add_argument('--survey', default='survey.json')
    ap.add_argument('--version', default='1.1.5'); ap.add_argument('--revision', default='')
    a = ap.parse_args(); repo = a.repo; S = json.load(open(a.survey, encoding='utf-8'))
    os.makedirs(os.path.join(repo, 'tools'), exist_ok=True)
    mp = os.path.join(repo, 'manual.json')
    M = json.load(open(mp, encoding='utf-8')) if os.path.exists(mp) else dict(schema=1, baseline=None, entries={})
    today = datetime.date.today().isoformat(); rev = a.revision or 'unknown'
    seen, new, changed, removed = set(), [], [], []
    for c in S['commands']:
        sl = slug(c['action']); seen.add(sl); sp = spec_slice(c, S['params']); sh = h(sp)
        fp = os.path.join(repo, 'tools', sl + '.json')
        if os.path.exists(fp):
            e = json.load(open(fp, encoding='utf-8'))
            if e['spec_hash'] == sh and e['state'] != 'Retired': continue
            # the entry's own spec slice, written by agents (option shown_in/text) or before plain defaults (BUG-4731)
            own = {k: e.get(k) for k in sp}
            own['options'] = [dict({k: o.get(k) for k in ('name', 'unit', 'required', 'description')},
                                   default=plain_default(o.get('default'))) for o in e.get('options') or []]
            kept = {o['name']: o for o in e.get('options') or []}
            for o in sp['options']:  # keep what an agent wrote for an option that is still there
                o.update({k: kept[o['name']][k] for k in ('shown_in', 'text') if k in kept.get(o['name'], {})})
            if h(own) == sh and e['state'] != 'Retired':
                e['spec_hash'] = sh; e['options'] = sp['options']
                json.dump(e, open(fp, 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
                M['entries'][sl] = dict(state=e['state'], hash=sh, cls=e['class']); continue
            e.update(sp); e['spec_hash'] = sh; e['class'] = e.get('class') or pclass(c, S['params'])
            if e['state'] == 'Retired': e['state'] = 'Pending'
            elif e['state'] in ('Published', 'Needs update'): e['state'] = 'Needs update'
            e['history'].append(dict(revision=rev, date=today, event='spec changed')); changed.append(sl)
        else:
            e = dict(command=c['action'], slug=sl, state='Pending', **{'class': pclass(c, S['params'])}, **sp, spec_hash=sh,
                     seed='', text=dict(en={}), runs=[], agent={}, bugs=[], verified=None,
                     history=[dict(revision=rev, date=today, event='created')]); new.append(sl)
        json.dump(e, open(fp, 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
        M['entries'][sl] = dict(state=e['state'], hash=sh, cls=e['class'])
    for sl in list(M['entries']):
        if sl not in seen and M['entries'][sl]['state'] != 'Retired':
            fp = os.path.join(repo, 'tools', sl + '.json'); e = json.load(open(fp, encoding='utf-8'))
            if e.get('kind') == 'page': continue  # preference pages are not ribbon tools (PLAN-034 R6)
            if any(w.get('tab') == 'Model tree' for w in e.get('where') or []): continue  # tree-menu tools (PLAN-035 A1)
            e['state'] = 'Retired'; e['history'].append(dict(revision=rev, date=today, event='removed from the ribbon'))
            json.dump(e, open(fp, 'w', encoding='utf-8', newline='\n'), indent=1, ensure_ascii=False)
            M['entries'][sl]['state'] = 'Retired'; removed.append(sl)
    M['tabs'] = S['tabs']
    M['baseline'] = M['baseline'] or dict(version=a.version, revision=rev, date=today, ribbon_hash=h(S['tabs']), tools=len(S['commands']))
    M['current'] = dict(version=a.version, revision=rev, date=today, ribbon_hash=h(S['tabs']), tools=len(S['commands']))
    json.dump(M, open(mp, 'w', encoding='utf-8', newline='\n'), indent=1)
    if new or changed or removed:
        cp = os.path.join(repo, 'changes.json'); C = json.load(open(cp, encoding='utf-8')) if os.path.exists(cp) else []
        C.append(dict(date=today, version=a.version, revision=rev, new=new, changed=changed, removed=removed)); json.dump(C, open(cp, 'w', encoding='utf-8', newline='\n'), indent=1)
    print(f'new {len(new)}  changed {len(changed)}  removed {len(removed)}  total {len(seen)}')
if __name__ == '__main__': main()
