"""Combine executed evidence without turning source declarations into GUI passes."""
import csv
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.ribbon_spec import RIBBON_SPEC

root = Path(sys.argv[1])
native = json.loads((root / 'noninteractive-campaign/results.json').read_text())
rerun = json.loads((root / 'manifold-qualification/results.json').read_text())
mcp = json.loads((root / 'mcp-six-models/results.json').read_text())
passed = [row for row in native + rerun if row['status'] == 'PASS']
assert len(passed) == 39, 'Incomplete native repeatability campaign'
assert len(mcp) == 6 and all(row['status']=='PASS' for row in mcp)
for row in mcp:
    candidates = [r for r in passed if r['model']==row['model']]
    assert candidates and all(abs(r['volume_mm3']-row['volume_mm3']) < 1e-6 for r in candidates)
operations = {step['command_id'] for row in passed for step in row['execution']['steps'] if step['committed']}
rows = []
for tab in RIBBON_SPEC:
    for group in tab.groups:
        for primary in group.buttons:
            for button in (primary, *primary.menu):
                excluded = button.facade.startswith(('MESH.', 'SOLVER.', 'PUB.'))
                rows.append({'id': f'CURRENT-{len(rows)+1:03}', 'tab': tab.label, 'group': group.label,
                    'label': button.label, 'action': button.action, 'operation': button.facade,
                    'declared_binding': button.status,
                    'native_geometry_case': 'PASS' if button.facade in operations else 'NOT_TESTED',
                    'physical_gui': 'NOT_APPLICABLE' if excluded else 'NOT_TESTED',
                    'reason': 'Outside CAD-only scope' if excluded else 'No computer control authorized in this phase; backend evidence is separate',
                    'evidence': 'noninteractive-campaign/results.json;manifold-qualification/results.json' if button.facade in operations else ''})
with (root / 'current-tool-coverage.csv').open('w', newline='', encoding='utf-8') as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
summary = {'native_passes': len(passed), 'mcp_models': len(mcp),
           'mcp_steps': sum(row['steps'] for row in mcp),
           'mcp_retry_checks': sum(row['retried_steps'] for row in mcp),
           'equivalent_model_volumes': True, 'controls': len(rows),
           'actions': len({r['action'] for r in rows}), 'executed_operations': sorted(operations),
           'physical_gui_this_phase': 'NOT_TESTED',
           'prior_failed_runs_retained': sum(row['status'] != 'PASS' for row in native),
           'models': [{'name': row['model'], 'volume_mm3': row['volume_mm3'], 'steps': row['steps']} for row in mcp]}
(root / 'noninteractive-summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
print(json.dumps(summary, indent=2))
