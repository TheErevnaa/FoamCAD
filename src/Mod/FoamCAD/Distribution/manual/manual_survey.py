"""PLAN-033 survey: reads the ribbon, command classes, icons and operation tables (no GUI import); writes survey.json."""
import ast, glob, hashlib, json, os, re, sys
from collections import defaultdict, Counter
SRC = os.environ.get('FOAMCAD_SRC', os.path.abspath(os.path.join(os.path.dirname(__file__), *['..']*5))); MOD = os.path.join(SRC, 'src', 'Mod', 'FoamCAD')
sys.path.insert(0, MOD)
from Gui.ribbon_spec import RIBBON_SPEC, SEARCH_KEYWORDS
import Gui.icon_map as im
from foamcad.facade.param_spec import SPEC

# ---- ribbon
acts = {}
def walk(b, tab, grp, parent):
    a = acts.setdefault(b.action, dict(action=b.action, places=[], status=b.status, facade=b.facade, icons=set(), labels=set(), large=b.large))
    a['places'].append(dict(tab=tab, group=grp, label=b.label, parent=parent, icon=b.icon))
    a['icons'].add(b.icon); a['labels'].add(b.label)
    if b.facade and not a['facade']: a['facade'] = b.facade
    for m in b.menu: walk(m, tab, grp, b.label)
tabs = []
for t in RIBBON_SPEC:
    tabs.append(dict(tab=t.label, groups=[g.label for g in t.groups]))
    for g in t.groups:
        for b in g.buttons: walk(b, t.label, g.label, None)

# ---- command classes by ast (no import of Gui: it needs the running application)
classes = {}; maps = {}
for f in glob.glob(MOD + r'\Gui\*.py'):
    try: tree = ast.parse(open(f, encoding='utf-8').read())
    except Exception: continue
    for n in ast.walk(tree):
        if isinstance(n, ast.ClassDef):
            at = {}
            for s in n.body:
                if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name) and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str):
                    at[s.targets[0].id] = s.value.value
            classes.setdefault(n.name, dict(bases=[b.id for b in n.bases if isinstance(b, ast.Name)], attrs=at, file=os.path.basename(f)))
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and isinstance(k.value, str) and re.match(r'^[A-Za-z]+_\w+$', k.value) and isinstance(v, ast.Name):
                    maps.setdefault(k.value, v.id)
def attr(cls, name, depth=0):
    c = classes.get(cls)
    if not c or depth > 6: return ''
    if c['attrs'].get(name): return c['attrs'][name]
    for b in c['bases']:
        r = attr(b, name, depth + 1)
        if r: return r
    return ''
srcs = {os.path.basename(f): open(f, encoding='utf-8').read() for f in glob.glob(MOD + r'\Gui\*.py')}
allsrc = '\n'.join(v for k, v in srcs.items() if k != 'ribbon_spec.py')

# ---- operations registry
from foamcad.agent.discovery import register_families
class _C:
    def __init__(s): s.handlers = {}
    def register(s, i, h): s.handlers[i] = h
c = _C(); register_families(c)
from foamcad.query import SPECS
registry = set(c.handlers) | {s.query_id for s in SPECS}

# ---- icons
def icon_file(key):
    if key not in im.ICON_MAP: return None
    rel = im.ICON_MAP[key]
    p = os.path.join(SRC, rel.replace('/', os.sep))
    return p if os.path.isfile(p) else ''
def norm_hash(p):
    t = open(p, 'rb').read()
    t = re.sub(rb'\s+', b' ', t)
    return hashlib.sha1(t).hexdigest()[:12]
files = {}
for k in {i for a in acts.values() for i in a['icons'] if i}:
    p = icon_file(k)
    files[k] = dict(path=p, rel=im.ICON_MAP.get(k), hash=norm_hash(p) if p else None)

out = dict(tabs=tabs, commands=[], icons=files)
for name, a in sorted(acts.items()):
    cls = maps.get(name, '')
    mt, tt = attr(cls, 'menu_text'), attr(cls, 'tool_tip')
    a2 = dict(action=name, status=a['status'], facade=a['facade'], places=a['places'], icons=sorted(i for i in a['icons'] if i),
              cls=cls, menu_text=mt, tool_tip=tt, class_icon_key=attr(cls, 'icon_key'),
              keywords=SEARCH_KEYWORDS.get(name, ''), op_in_registry=(a['facade'] in registry or a['facade'] in SPEC) if a['facade'] else None,
              mentioned=bool(re.search(re.escape(name) + r'\b', allsrc)), registered_map=name in maps)
    out['commands'].append(a2)
ribbon_ops = {a['facade'] for a in acts.values() if a['facade']}
out['ops_total'] = len(registry | set(SPEC)); out['ops_without_button'] = sorted((registry | set(SPEC)) - ribbon_ops)
out['registry_n'] = len(registry); out['spec_n'] = len(SPEC)
# params of ribbon operations
pp = {}
for op in sorted(ribbon_ops & set(SPEC)):
    rows = []
    for n, p in SPEC[op].items():
        rows.append(dict(name=n, type=str(getattr(p, 'type', '')), required=bool(getattr(p, 'required', False)), description=getattr(p, 'description', '') or '', default=repr(getattr(p, 'default', None)) if getattr(p, 'default', None) is not None else '', unit=str(getattr(p, 'unit', '') or '')))
    pp[op] = rows
# M7 D-B046-6: a QUERY.* button's options are its QuerySpec params (param_spec has none for queries)
QUERY_PARAM_TEXT = {
    'revision': 'Revision whose answer is shown; empty means the current model.',
    'target': "Object or subelement measured: 'Object' or 'Object.FaceN'.",
    'density': "Density for the mass (kg/m3, or text such as '7.85 g/cm3'); else the object's material.",
    'mass': "Mass (kg) that overrides density and material.",
    'section_plane': "Plane of a cross-section to report: XY, XZ, YZ, 'Object.FaceN' or a normal.",
    'section_offset': 'Offset of the section plane (mm).',
    'left': 'The older revision of the comparison.',
    'right': 'The newer revision of the comparison.',
    'release_class': 'Narrows the answer to one release class; empty lists every class.',
}
for s in SPECS:
    if s.query_id in ribbon_ops and s.query_id not in pp and getattr(s, 'params', ()):
        pp[s.query_id] = [dict(name=n, type='', required=bool(req), description=QUERY_PARAM_TEXT.get(n, ''), default='',
                               unit='mm' if n == 'section_offset' else '') for n, req in s.params]
out['params'] = pp
json.dump(out, open(sys.argv[1] if len(sys.argv) > 1 else 'survey.json', 'w', encoding='utf-8'), indent=1, default=str)
print(len(out['commands']), 'commands;', sum(1 for c in out['commands'] if c['cls']), 'with a class found;', len(registry), 'registry ops;', len(out['ops_without_button']), 'without button;', len(pp), 'ops with params')
