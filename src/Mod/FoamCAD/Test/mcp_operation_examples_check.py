"""SM-53: run every published operation example through the real stdio MCP boundary.

Each recipe of ``operation_examples`` (published by ``operation_resource``
next to the parameters of the operation it is named for) runs step by step
with a lost-reply retry at every step, is exported and reopened. Acceptance
per recipe: its last step, the named operation, succeeds; when it creates
shapes they are valid, and when it creates nothing it returns a report.
"""
import struct
import sys
import zlib
from mcp_plan_check import run
from foamcad.agent.examples import operation_examples


def write_png(path, width, height):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + b"\x20\x40\x80" * width for _ in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return str(path)


def accept(name, inspection, results):
    last = results[-1]['result']['steps'][0]
    shapes = {o['id']: o for o in inspection['objects'] if 'valid' in o}
    created = [c['identifier'] for r in results for c in r['result']['steps'][0]['created']]
    made = [c['identifier'] for c in last['created']]
    for ident in made:
        if ident in shapes:
            assert shapes[ident]['valid'], '%s is not valid' % ident
    kinds = [a['kind'] for a in last.get('artifacts', [])]
    assert made or kinds, '%s created nothing and reported nothing' % name
    final_id = [i for i in created if i in shapes][-1]
    return final_id, {'operation': name[3:], 'created': made, 'artifacts': kinds,
                      'solids': [shapes[i]['solids'] for i in made if i in shapes]}


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    from _native import check_output_root  # BUG-3289
    root = check_output_root() / 'mcp-operation-examples'
    root.parent.mkdir(parents=True, exist_ok=True)
    picture = write_png(root.parent / 'blueprint.png', 40, 20)
    sys.exit(0 if run(root, operation_examples(picture), accept) else 1)
