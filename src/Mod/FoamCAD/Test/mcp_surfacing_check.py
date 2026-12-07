"""SM-51: build the four surfacing recipes through the real stdio MCP boundary.

Each recipe of ``surfacing_corpus`` (the ones ``workflow_examples`` publishes)
runs step by step with a lost-reply retry at every step, is exported and
reopened. Acceptance per recipe:

- S01 car body and S02 fairing end in one valid solid;
- S03 duct ends in a valid face, and both blend seams measure G2;
- S04 hole patch ends in a valid face, and its seam measures at least G1.
"""
import sys
from mcp_plan_check import run
from foamcad.agent.examples import surfacing_corpus

#: recipe -> (solid expected, lowest acceptable continuity of every seam check)
EXPECT = {
    'S01 Car body from a curve network': (True, None),
    'S02 Aircraft fairing': (True, None),
    'S03 Duct with G2 transitions': (False, 'G2'),
    'S04 Fill a hole G1 to its surroundings': (False, 'G1'),
}
ORDER = ('G0', 'G1', 'G2')


def accept(name, inspection, results):
    solid, lowest = EXPECT[name]
    created = [c['identifier'] for r in results for c in r['result']['steps'][0]['created']]
    final_id = created[-1]
    shape = next(o for o in inspection['objects'] if o['id'] == final_id)
    assert shape['valid'], '%s is not valid' % final_id
    if solid:
        assert shape['solids'] == 1, '%s has %s solids' % (final_id, shape['solids'])
    seams = [a['payload'] for r in results for a in r['result']['steps'][0].get('artifacts', [])
             if a['kind'] == 'surface_continuity_report']
    if lowest is not None:
        assert seams, 'no continuity report'
        for seam in seams:
            assert seam['achieved'] in ORDER[ORDER.index(lowest):], \
                '%s measures %s, below %s' % (seam['faces'], seam['achieved'], lowest)
    fields = {'final': final_id, 'solids': shape['solids'],
              'seams': [{'faces': s['faces'], 'achieved': s['achieved'],
                         'g0_mm': s['g0']['max_gap_mm'], 'g1_deg': s['g1']['max_angle_deg'],
                         'g2_ratio': s['g2']['max_ratio_to_allowed']} for s in seams]}
    if solid:
        fields['volume_mm3'] = shape['volume_mm3']
    return final_id, fields


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    from _native import check_output_root  # BUG-3289
    sys.exit(0 if run(check_output_root() / 'mcp-surfacing', surfacing_corpus(), accept) else 1)
