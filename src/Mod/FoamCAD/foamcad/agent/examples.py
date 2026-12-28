# SPDX-License-Identifier: LGPL-2.1-or-later
"""Small editable CAD recipes for exercising the agent workflow without meshing."""
import math
from pathlib import Path

from .job import JobStep
from .codec import FaceQuery, OutputRef
from ..facade import Quantity


def direct_manipulation_corpus():
    """Version-1 additive Pull policies, executable by the same MCP workflow tools."""
    recipes = {}
    for policy in ('new_body', 'join', 'cut', 'new_component'):
        params = {'base': OutputRef('Block'), 'faces': [6],
                  'distance': Quantity(-2 if policy == 'cut' else 2, 'mm'),
                  'result_policy': policy, 'name': 'Pulled'}
        if policy in ('join', 'cut'):
            params['target_body'] = OutputRef('Block')
        if policy == 'new_component':
            params['component_name'] = 'Separate component'
        recipes['Direct Pull ' + policy] = [box('Block', (10,10,10)),
            JobStep('DIRECT.PULL.PLANAR', params, step_id='pull')]
    return recipes


def box(alias, dimensions, position=(0, 0, 0)):
    return JobStep("CAD.PRIMITIVE.CREATE", {
        "kind": "box", "name": alias,
        **{key: Quantity(value, "mm") for key, value in zip(("length", "width", "height"), dimensions)},
        "position": [Quantity(v, "mm") for v in position],
    }, step_id=alias)


def combine(alias, base, tool, operation="FUSE"):
    return JobStep("CAD.BOOLEAN." + operation, {"base": OutputRef(base), "tool": OutputRef(tool), "name": alias}, step_id=alias)


def corpus():
    house = [box("Walls", (80, 60, 40)), box("Roof", (90, 70, 10), (-5, -5, 40)),
             combine("House", "Walls", "Roof"),
             JobStep("CAD.PRIMITIVE.CREATE", {"kind": "cylinder", "name": "Chimney", "radius": Quantity(5, "mm"), "height": Quantity(20, "mm"), "position": [Quantity(v, "mm") for v in (20, 20, 50)]}, step_id="chimney"),
             combine("HouseComplete", "House", "chimney")]
    plane = [box("Fuselage", (80, 12, 12)), box("Wing", (20, 100, 4), (30, -44, 4)),
             combine("WingBody", "Fuselage", "Wing"), box("Tail", (15, 40, 3), (0, -14, 8)),
             combine("Airplane", "WingBody", "Tail"), box("Enclosure", (180, 160, 100), (-30, -60, -30)),
             combine("FluidDomain", "Enclosure", "Airplane", "CUT")]
    pipe = [JobStep("CAD.PRIMITIVE.CREATE", {"kind": "cylinder", "name": name, "radius": Quantity(radius, "mm"), "height": Quantity(60, "mm")}, step_id=name)
            for name, radius in (("Outer", 10), ("Inner", 8))]
    pipe.append(combine("Pipe", "Outer", "Inner", "CUT"))
    rounded = [box("Block", (30, 20, 10)), JobStep("CAD.FILLET", {"base": OutputRef("Block"), "radius": Quantity(1, "mm"), "edges": [1]}, step_id="round")]
    return {"House": house, "House with pitched roof": pitched_house(), "Airplane fluid domain": plane,
            "Straight pipe": pipe, "Rounded block": rounded}


def pitched_house():
    """A 10 x 7 m house with a 30 degree hip roof and eaves: one closed solid, ready for CFD.ENCLOSURE.BOX with
    subtract_obstacles.

    CAD.BIM.ROOF makes a roof slab that is open underneath. Resting on the walls it touches them along lines only
    and shuts in a second fluid region (the attic). So the attic is filled by the same roof once more, thick enough
    to reach from inside the walls to inside the slab. ``run`` is half the width of the house: the slopes then meet
    in a ridge (a shorter run leaves the top open)."""
    mm = lambda v: Quantity(v, "mm")  # noqa: E731

    def hip_roof(alias, level, thickness, overhang, note):
        outline = alias + "Outline"
        return [JobStep("CAD.SKETCH.CONSTRAIN", {"plane": "XY", "position": [mm(0), mm(0), mm(level)],
                                                 "width": mm(10000), "height": mm(7000), "name": outline},
                        step_id=outline),
                JobStep("CAD.BIM.ROOF", {"base": OutputRef(outline), "slope": Quantity(30, "deg"), "run": mm(3500),
                                         "thickness": mm(thickness), "overhang": mm(overhang), "label": alias},
                        step_id=alias, note=note)]

    return [box("Walls", (10000, 7000, 3000), (-5000, -3500, 0)),
            *hip_roof("Roof", 3000, 200, 400, "Roof slab with eaves, from the top of the walls"),
            *hip_roof("Attic", 900, 1900, 0, "Fills the attic: overlaps the walls below and the roof slab above"),
            JobStep("CAD.BOOLEAN.FUSE", {"base": OutputRef("Walls"), "tools": [OutputRef("Attic"), OutputRef("Roof")],
                                         "name": "PitchedHouse"}, step_id="PitchedHouse")]


def cylinder(alias, radius, height, position=(0, 0, 0), axis='Z'):
    params = {'kind': 'cylinder', 'name': alias, 'radius': Quantity(radius, 'mm'),
              'height': Quantity(height, 'mm'), 'position': [Quantity(v, 'mm') for v in position]}
    if axis != 'Z':
        params.update(rotation=Quantity(90, 'deg'), axis='Y' if axis == 'X' else 'X')
    return JobStep('CAD.PRIMITIVE.CREATE', params, step_id=alias)


def _unite(parts, final):
    steps = []
    current = parts[0].step_id
    steps.append(parts[0])
    for index, part in enumerate(parts[1:], 1):
        steps.append(part)
        name = final if index == len(parts) - 1 else final + str(index)
        steps.append(combine(name, current, part.step_id))
        current = name
    return steps


def qualification_corpus():
    """Six benchmark intents, with native feature dependencies and no solver."""
    house = _unite([box('Base', (80, 60, 40)), box('Roof', (90, 70, 8), (-5, -5, 40)),
        box('Chimney', (10, 10, 20), (15, 15, 48)), box('Annex', (20, 30, 25), (80, 10, 0)),
        box('Canopy', (25, 35, 5), (80, 7.5, 25))], 'House')
    plane = _unite([box('Fuselage', (80, 12, 12)), box('Wing', (20, 100, 4), (30, -44, 4)),
        box('Tail', (15, 40, 3), (0, -14, 8)), box('Fin', (12, 3, 18), (0, 4, 10)),
        box('Nose', (10, 10, 10), (80, 1, 1))], 'Airplane')
    parts = [box('Chassis', (80, 30, 8), (0, 0, 8)),
             box('Cabin', (35, 28, 18), (25, 1, 16)), box('Hood', (20, 28, 8), (60, 1, 16))]
    for x in (15, 65):
        parts.append(cylinder('Axle' + str(x), 3, 42, (x, 36, 10), 'Y'))
        for y in (-2, 36):
            parts.append(cylinder('Wheel' + str(x) + ('L' if y == -2 else 'R'), 10, 6, (x, y, 10), 'Y'))
    car = _unite(parts, 'Car')
    car += [box('Enclosure', (180, 100, 100), (-40, -30, -20)),
            combine('FluidDomain', 'Enclosure', 'Car', 'CUT')]
    manifold = [box('Block', (60, 40, 40)),
                JobStep('CAD.CHAMFER', {'base': OutputRef('Block'), 'distance': Quantity(.3, 'mm'), 'edges': [1]}, step_id='DressedBlock'),
                cylinder('MainBore', 7, 64, (-2, 20, 20), 'X'),
                combine('Passage', 'DressedBlock', 'MainBore', 'CUT'),
                cylinder('BranchBore', 6, 24, (30, 20, 20)),
                combine('Tee', 'Passage', 'BranchBore', 'CUT')]
    current = 'Tee'
    for index, (x, y) in enumerate(((8, 8), (8, 32), (52, 8), (52, 32))):
        boss, fused, hole, cut = ('Boss'+str(index), 'BossAdded'+str(index), 'Bolt'+str(index), 'Drilled'+str(index))
        manifold += [cylinder(boss, 5, 5, (x, y, 40)), combine(fused, current, boss),
                     cylinder(hole, 2, 47, (x, y, -1)), combine(cut, fused, hole, 'CUT')]
        current = cut
    duct = []
    for prefix, sizes in (('Outer', ((40, 30), (35, 25), (30, 20))),
                          ('Inner', ((36, 26), (31, 21), (26, 16)))):
        for index, (w, h) in enumerate(sizes):
            duct.append(JobStep('CAD.SKETCH.CONSTRAIN', {'name': prefix+str(index), 'plane': 'XY',
                'width': Quantity(w, 'mm'), 'height': Quantity(h, 'mm'),
                'position': [Quantity(v, 'mm') for v in (index*5, index*3, index*30)]}, step_id=prefix+str(index)))
        duct.append(JobStep('CAD.LOFT', {'name': prefix, 'sections': [OutputRef(prefix+str(i)) for i in range(3)],
            'solid': True, 'ruled': False}, step_id=prefix))
    duct.append(combine('Duct', 'Outer', 'Inner', 'CUT'))
    duct += [box('Foot', (50, 8, 5), (-25, -19, 0)), combine('MountedDuct', 'Duct', 'Foot')]
    housing = [box('Blank', (80, 60, 40)), box('Cavity', (68, 48, 36), (6, 6, 6)),
               combine('Housing', 'Blank', 'Cavity', 'CUT')]
    current = 'Housing'
    for index, (x, y) in enumerate(((3, 3), (77, 3), (3, 57), (77, 57))):
        hole = 'Mount' + str(index)
        cut = 'HousingDrilled' + str(index)
        housing += [cylinder(hole, 1, 44, (x, y, -1)), combine(cut, current, hole, 'CUT')]
        current = cut
    return {'B01 House': house, 'B02 Airplane': plane, 'B03 Car fluid domain': car,
            'B04 T manifold': manifold, 'B05 Transition duct': duct, 'B06 Project housing': housing}


def _pt(x, y, z):
    return [Quantity(round(v, 6), 'mm') for v in (x, y, z)]


def spline(alias, points, closed=False):
    return JobStep('CAD.CURVE.CREATE', {'kind': 'spline', 'name': alias, 'closed': closed,
                                        'points': [_pt(*p) for p in points]}, step_id=alias)


def face_of(step):
    """The one face of a step's surface, as 'Obj.FaceN'."""
    return FaceQuery(OutputRef(step), {'type': 'face'}, 'dotted')


def edge_of(step, min_length, max_length):
    """The one edge of a step's result whose length is within the bounds, as 'Obj.EdgeN'."""
    return FaceQuery(OutputRef(step), {'type': 'edge', 'min_length': min_length,
                                       'max_length': max_length}, 'dotted')


def _arc(x, radius, zc, n=9):
    """A half circle in the plane x, on the +Y side of the XZ symmetry plane."""
    return [(x, radius * math.cos(a), zc + radius * math.sin(a))
            for a in (math.pi * (k / (n - 1) - 0.5) for k in range(n))]


def surfacing_corpus():
    """SM-51: class-A surfacing recipes, each runnable through the MCP workflow tools."""
    # Car body: a half roof z(x, y) as a Gordon network of 5 profiles and 3
    # guides that meet at their sample points, thickened into a 2 mm panel.
    def roof(x, y):
        return (40 + 30 * math.sin(math.pi * x / 400)) * (1 - 0.4 * (y / 80) ** 2)
    car = [spline('Profile%d' % x, [(x, y, roof(x, y)) for y in range(0, 81, 10)]) for x in range(0, 401, 100)]
    car += [spline('Guide%d' % y, [(x, y, roof(x, y)) for x in range(0, 401, 25)]) for y in (0, 40, 80)]
    car += [JobStep('CAD.SURFACE.NETWORK', {'name': 'Roof', 'profiles': [OutputRef('Profile%d' % x) for x in range(0, 401, 100)],
                                            'guides': [OutputRef('Guide%d' % y) for y in (0, 40, 80)]}, step_id='Roof'),
            JobStep('CAD.SURFACE.THICKEN', {'name': 'RoofPanel', 'source': [OutputRef('Roof')],
                                            'thickness': Quantity(2, 'mm')}, step_id='RoofPanel')]

    # Aircraft fairing: a streamlined pod lofted through elliptic sections,
    # leaving its nose along the axis, fused to a wing box.
    stations = ((0, 4), (30, 15), (80, 18), (140, 6))
    fairing = [spline('Section%d' % x, [(x, 1.2 * r * math.cos(a), r * math.sin(a))
                                          for a in (2 * math.pi * k / 12 for k in range(12))], closed=True)
               for x, r in stations]
    fairing += [JobStep('CAD.LOFT', {'name': 'Pod', 'sections': [OutputRef('Section%d' % x) for x, _ in stations],
                                     'solid': True, 'start': 'normal'}, step_id='Pod'),
                box('Wing', (40, 120, 4), (50, -60, -2)), combine('Fairing', 'Pod', 'Wing')]

    # Duct: tapered half inlet and outlet (symmetric about XZ), offset 30 mm
    # in z, joined by a G2 blend; the seams are then checked for G2.
    duct = [spline(alias, _arc(x, r, zc)) for alias, x, r, zc in
            (('InletMouth', 0, 20, 0), ('InletEnd', 60, 18, 0), ('OutletStart', 120, 18, 30), ('OutletEnd', 180, 16, 30))]
    duct += [JobStep('CAD.LOFT', {'name': name, 'sections': [OutputRef(a), OutputRef(b)], 'solid': False},
                     step_id=name) for name, a, b in (('Inlet', 'InletMouth', 'InletEnd'), ('Outlet', 'OutletStart', 'OutletEnd'))]
    duct += [JobStep('CAD.SURFACE.BLEND', {'name': 'Transition', 'continuity': 'G2',
                                           'first_edge': edge_of('Inlet', 55, 58),
                                           'second_edge': edge_of('Outlet', 55, 58)}, step_id='Transition'),
             JobStep('CAD.SURFACE.CONTINUITY', {'first': face_of('Inlet'), 'second': face_of('Transition')},
                     step_id='InletSeam'),
             JobStep('CAD.SURFACE.CONTINUITY', {'first': face_of('Transition'), 'second': face_of('Outlet')},
                     step_id='OutletSeam')]

    # Hole: a curved panel with a round hole cut by a cylinder, filled G1 to
    # the panel, then the seam is checked.
    def bulge(x, y):
        return 10 - 0.002 * ((x - 50) ** 2 + (y - 50) ** 2)
    hole = [spline('Rail%d' % y, [(x, y, bulge(x, y)) for x in range(0, 101, 10)]) for y in (0, 50, 100)]
    hole += [JobStep('CAD.LOFT', {'name': 'Panel', 'sections': [OutputRef('Rail%d' % y) for y in (0, 50, 100)],
                                  'solid': False}, step_id='Panel'),
             cylinder('Cutter', 12, 40, (50, 50, -20)),
             JobStep('CAD.SURFACE.TRIM', {'name': 'Holed', 'target': [OutputRef('Panel')], 'tool': [OutputRef('Cutter')],
                                          'keep': [_pt(5, 5, bulge(5, 5))]}, step_id='Holed'),
             # The cylinder's seam splits the hole into a 20 mm and a 56 mm edge.
             JobStep('CAD.SURFACE.FILL', {'name': 'Patch', 'method': 'filling', 'boundaries': [
                 {'edge': edge_of('Holed', low, high), 'continuity': 'G1', 'support': face_of('Holed')}
                 for low, high in ((15, 25), (50, 60))]}, step_id='Patch'),
             JobStep('CAD.SURFACE.CONTINUITY', {'first': face_of('Holed'), 'second': face_of('Patch')}, step_id='PatchSeam')]
    return {'S01 Car body from a curve network': car, 'S02 Aircraft fairing': fairing,
            'S03 Duct with G2 transitions': duct, 'S04 Fill a hole G1 to its surroundings': hole}


def _patch(alias, x0, x1, half_widths=(20, 20), lift=0.0):
    """Two straight-ish rails lofted into an open patch from x0 to x1 (y from 0)."""
    rails = []
    for x, half in zip((x0, x1), half_widths):
        rails.append(spline('%s%d' % (alias, x), [(x, y, lift * math.sin(math.pi * y / (2 * half)))
                                                   for y in (0, half / 2, half, 1.5 * half, 2 * half)]))
    return rails + [JobStep('CAD.LOFT', {'name': alias, 'sections': [OutputRef(r.step_id) for r in rails],
                                         'solid': False}, step_id=alias)]


#: BUG-3420: a picture every install has (BUG-2910: a path is absolute), so the CAD.REFERENCE.IMAGE recipe runs as
#: published; ``/images/blueprint.png`` existed nowhere.
SHIPPED_PICTURE = str(Path(__file__).resolve().parents[2] / 'Resources' / 'branding' / 'foamcad-splash.png')


def operation_examples(picture=SHIPPED_PICTURE):
    """SM-53: one short runnable recipe per surfacing-plan operation that the
    larger corpora do not already show. Each ends with the operation it is
    named for; ``picture`` is the image file CAD.REFERENCE.IMAGE places."""
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    top = lambda step, form='dotted': FaceQuery(OutputRef(step), {'type': 'face', 'normal': '+z'}, form)  # noqa: E731
    recipes = {}

    def add(op, fixture, **params):
        alias = op.rsplit('.', 1)[-1].title()
        recipes['Op ' + op] = fixture + [JobStep(op, params, step_id=alias)]

    # A batch child names an earlier child of the same batch by OutputRef.
    add('CAD.BATCH', [], steps=[
        {'id': 'a', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': {'kind': 'box', 'name': 'BatchA', 'length': mm(20),
                                                                 'width': mm(10), 'height': mm(10)}},
        {'id': 'b', 'operation': 'CAD.PRIMITIVE.CREATE', 'params': {'kind': 'box', 'name': 'BatchB', 'length': mm(10),
                                                                 'width': mm(10), 'height': mm(20)}},
        {'id': 'fuse', 'operation': 'CAD.BOOLEAN.FUSE', 'params': {'base': OutputRef('a'), 'tool': OutputRef('b'),
                                                              'name': 'BatchL'}}])
    add('CAD.CURVATURE', [cylinder('Can', 10, 30)], target=OutputRef('Can'),
        faces=[FaceQuery(OutputRef('Can'), {'type': 'face', 'surface': 'cylinder'}, 'index')], samples=8)
    wave = spline('Wave', [(x, 10 * math.sin(math.pi * x / 50), 0) for x in range(0, 101, 10)])
    add('CAD.CURVE.ANALYZE', [wave], target=OutputRef('Wave'), samples=64)
    rails = [spline('RailA', [(0, 0, 0), (20, 5, 0), (40, 0, 0)]), spline('RailB', [(60, 20, 5), (80, 25, 5), (100, 20, 5)])]
    add('CAD.CURVE.BLEND', rails, name='Bridge', start=edge_of('RailA', 1, 100), start_end='end',
        end=edge_of('RailB', 1, 100), end_end='start', continuity='G2')
    add('CAD.CURVE.EDIT', [wave], target=OutputRef('Wave'), action='move_poles', poles=[3], delta=_pt(0, 0, 5))
    add('CAD.CURVE.INTERSECT', [box('Block', (40, 40, 20)), cylinder('Post', 8, 40, (20, 20, -10))],
        name='Collar', a=OutputRef('Block'), b=OutputRef('Post'))
    add('CAD.CURVE.PROJECT', [box('Plate', (100, 60, 10)), spline('Outline', [(10, 10, 30), (50, 40, 30), (90, 15, 30)])],
        name='Imprint', source=OutputRef('Outline'), targets=[top('Plate')], direction=[0, 0, -1])
    add('CAD.FILLET.VARIABLE', [box('Block', (30, 20, 10))], name='Tapered', base=OutputRef('Block'), edges=[1],
        radius_start=mm(1), stations=[{'at': 0.5, 'radius': mm(2.5)}], radius_end=mm(1.5))
    add('CAD.MEASURE', [box('Block', (30, 20, 10))], target=OutputRef('Block'))
    add('CAD.REFERENCE.IMAGE', [box('Hull', (200, 20, 40))], file=picture, name='Blueprint', plane='XZ', width=mm(200))
    add('CAD.SHELL', [box('Tray', (60, 40, 20))], name='Hollow', base=OutputRef('Tray'), faces=[top('Tray', 'index')],
        thickness=mm(2), inward=True)
    add('CAD.SKETCH.CREATE', [box('Hull', (200, 20, 40))], name='Station', plane='YZ', offset=mm(50))
    patch = _patch('Patch', 0, 60, lift=4)
    add('CAD.SURFACE.OFFSET', patch, name='Skin', source=OutputRef('Patch'), distance=mm(2))
    recipes['Op CAD.SURFACE.DEVIATION'] = recipes['Op CAD.SURFACE.OFFSET'] + [JobStep(
        'CAD.SURFACE.DEVIATION', {'target': OutputRef('Offset'), 'reference': OutputRef('Patch'), 'tolerance': mm(2.5)},
        step_id='Deviation')]
    # D5: curve offset / trim / on surface / mesh section, the two-rail sweep, the edge tolerance report
    add('CAD.CURVE.OFFSET', [spline('Arc', [(0, 0, 0), (20, 10, 0), (40, 0, 0)])], name='Parallel',
        source=OutputRef('Arc'), distance=mm(3))
    add('CAD.CURVE.TRIM', [spline('Long', [(0, 0, 0), (20, 0, 0), (40, 0, 0)]),
                           spline('Cut', [(20, -10, 0), (20, 0, 0), (20, 10, 0)])],
        name='Shortened', source=OutputRef('Long'), boundary=OutputRef('Cut'), keep='start')
    add('CAD.CURVE.ON_SURFACE', patch, name='Drawn', face=face_of('Patch'), uv=[[0.2, 0.2], [0.5, 0.7], [0.8, 0.3]])
    add('CAD.CURVE.MESH_SECTION', [cylinder('Can', 10, 30)], name='Slices', source=OutputRef('Can'), axis='Z',
        stations=[mm(10), mm(20)])
    add('CAD.SURFACE.SWEEP2', [spline('Prof', [(0, 0, 0), (5, 3, 0), (10, 0, 0)]),
                               spline('RailOne', [(0, 0, 0), (0, 10, 5), (0, 20, 10)]),
                               spline('RailTwo', [(10, 0, 0), (10, 10, 5), (10, 20, 10)])],
        name='Skin2', profile=OutputRef('Prof'), rail1=OutputRef('RailOne'), rail2=OutputRef('RailTwo'))
    add('CAD.SURFACE.TOLERANCE', patch, target=OutputRef('Patch'))
    add('CAD.SURFACE.EDIT', patch, name='Dented', target=face_of('Patch'), action='move_poles', poles=[[1, 2]],
        normal=mm(3))
    add('CAD.SURFACE.EXTEND', _patch('Patch', 0, 60, (20, 15)), name='Longer', edge=edge_of('Patch', 38, 45),
        length=mm(10))
    # B3 (SF-3/5/6): a ruled surface between two curves, a flipped patch, a rebuilt patch.
    add('CAD.SURFACE.RULED', [spline('RuleA', [(0, 0, 0), (10, 5, 2), (20, 10, 0)]),
                              spline('RuleB', [(0, 0, 12), (10, 5, 14), (20, 10, 12)])],
        name='Ruled', curves=[OutputRef('RuleA'), OutputRef('RuleB')])
    add('CAD.SURFACE.ORIENT', patch, name='Flipped', source=OutputRef('Patch'), action='flip')
    add('CAD.SURFACE.REBUILD', patch, name='Rebuilt', source=face_of('Patch'), u_poles=4, v_poles=5,
        tolerance=mm(3))
    kinked = _patch('Left', 0, 50, lift=4) + _patch('Right', 50, 100, lift=4)[1:]
    kinked[-1] = JobStep('CAD.LOFT', {'name': 'Right', 'sections': [OutputRef('Left50'), OutputRef('Right100')],
                                      'solid': False}, step_id='Right')
    add('CAD.SURFACE.MATCH', kinked, name='Matched', target=OutputRef('Right'), reference=OutputRef('Left'),
        continuity='G1')
    add('CAD.SURFACE.SEW', kinked, name='Sewn', sources=[OutputRef('Left'), OutputRef('Right')], tolerance=mm(0.01))
    half = [spline('Hoop%d' % x, _arc(x, r, 0)) for x, r in ((0, 10), (50, 16), (100, 8))]
    half += [JobStep('CAD.LOFT', {'name': 'Half', 'sections': [OutputRef(s.step_id) for s in half], 'solid': False},
                     step_id='Half')]
    add('CAD.SURFACE.SYMMETRIC', half, name='Whole', half=[OutputRef('Half')], plane='XZ', continuity='G1')
    add('CAD.SWEEP', [spline('Spine', [(0, 0, 0), (30, 0, 0), (60, 0, 10), (100, 0, 30)]),
                      spline('Ring', [(0, 5 * math.cos(a), 5 * math.sin(a)) for a in
                                      (2 * math.pi * k / 12 for k in range(12))], closed=True)],
        name='Tube', profile=OutputRef('Ring'), path=OutputRef('Spine'), solid=True)
    # B1: solid features.
    add('CAD.SCALE', [box('Block', (30, 20, 10))], name='Bigger', target=[OutputRef('Block')], factor=2)
    add('CAD.DOME', [box('Cap', (30, 30, 10))], name='Domed', face=top('Cap'), height=mm(6))
    return recipes
