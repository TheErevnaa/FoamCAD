# SPDX-License-Identifier: LGPL-2.1-or-later
"""An in-memory document and a ChangeSetApi over it, for testing the replica protocol in plain CPython.

The fake follows the contract of P2-DES section 1: a monotonic `seq` that moves once per recorded event,
per-(object, property) sequence numbers, tombstones with a floor, strict and merge apply, snapshots that keep
ids. It is a model of the contract, not of the C++ implementation: the real binding is tested separately.
"""

import contextlib
import hashlib
import json
import random

from foamcad.replica.changeset_api import ApiConflict, ApiResyncRequired
from foamcad.replica.errors import RESYNC_JOURNAL, RESYNC_TOMBSTONES


class FakeDoc:
    def __init__(self, uid="uid-1", name="Doc", tomb_cap=100000):
        self.Uid, self.Name = uid, name
        self.objects = {}  # id -> {"name","type","props"}
        self.seq = 0
        self.floor = 0
        self.created = {}  # id -> seq
        self.prop_seq = {}  # (id, prop) -> seq
        self.gone_seq = {}  # (id, prop) -> seq of a removed dynamic property
        self.tombs = {}  # id -> (name, seq)
        self.next_id = 1
        self.tomb_cap = tomb_cap
        self.recording = True
        self.ApplyingChangeSet = False

    def _tick(self):
        self.seq += 1
        return self.seq

    # -- the operations the "user" performs -------------------------------------------------------------
    def add(self, name, type_id="Part::Feature", **props):
        oid = self.next_id
        self.next_id += 1
        self.objects[oid] = {"name": name, "type": type_id, "props": {}}
        self.tombs.pop(oid, None)
        if self.recording:
            self.created[oid] = self._tick()
        for key, value in props.items():
            self.set(oid, key, value)
        return oid

    def set(self, oid, prop, value):
        self.objects[oid]["props"][prop] = value
        if self.recording:
            self.prop_seq[(oid, prop)] = self._tick()

    def delete(self, oid):
        obj = self.objects.pop(oid)
        self.created.pop(oid, None)
        for key in [k for k in self.prop_seq if k[0] == oid]:
            del self.prop_seq[key]
        if self.recording:
            self.tombs[oid] = (obj["name"], self._tick())
            while len(self.tombs) > self.tomb_cap:
                oldest = min(self.tombs, key=lambda k: self.tombs[k][1])
                self.floor = max(self.floor, self.tombs.pop(oldest)[1])

    def remove_prop(self, oid, prop):
        del self.objects[oid]["props"][prop]
        self.prop_seq.pop((oid, prop), None)
        if self.recording:
            self.gone_seq[(oid, prop)] = self._tick()

    def random_op(self, rng: random.Random, serial: int):
        ids = sorted(self.objects)
        choice = rng.random()
        if not ids or choice < 0.2:
            return self.add(f"Obj{serial}", rng.choice(["Part::Box", "Part::Cut", "Sketcher::SketchObject"]),
                            Label=f"L{serial}", Length=rng.random() * 100)
        oid = rng.choice(ids)
        if choice < 0.6:
            self.set(oid, rng.choice(["Length", "Width", "Placement", "Label"]), rng.random())
        elif choice < 0.7:
            self.set(oid, f"Dyn{rng.randint(0, 3)}", [rng.random(), "x"])
        elif choice < 0.8:
            dyn = [p for p in self.objects[oid]["props"] if p.startswith("Dyn")]
            if dyn:
                self.remove_prop(oid, dyn[0])
        elif choice < 0.9:
            self.set(oid, "Label", f"renamed{serial}")  # rename
        else:
            self.delete(oid)
        return oid


class FakeApi:
    """Implements foamcad.replica.changeset_api.ChangeSetApi over FakeDoc."""

    def __init__(self):
        self.exports = 0
        self.applies = 0
        self.fail_next_apply = None  # an exception instance to raise once
        self.opened = []
        self.closed = []

    # -- ChangeSetApi ------------------------------------------------------------------------------------
    def seq(self, doc):
        return doc.seq

    def tomb_floor(self, doc):
        return doc.floor

    def doc_uuid(self, doc):
        return doc.Uid

    def export(self, doc, from_seq):
        self.exports += 1
        if from_seq < doc.floor:
            raise ApiResyncRequired(RESYNC_TOMBSTONES if doc.floor else RESYNC_JOURNAL, "below floor")
        changed = {}
        for oid, obj in doc.objects.items():
            new = doc.created.get(oid, 0) > from_seq
            props = {p: v for p, v in obj["props"].items() if doc.prop_seq.get((oid, p), 0) > from_seq}
            gone = [p for (i, p), s in doc.gone_seq.items() if i == oid and s > from_seq]
            if new or props or gone:
                changed[oid] = {"name": obj["name"], "type": obj["type"], "new": new, "props": props, "gone": gone,
                                "seq": {p: doc.prop_seq[(oid, p)] for p in props}}
        deleted = [oid for oid, (_n, s) in doc.tombs.items() if s > from_seq]
        info = {"from": from_seq, "to": doc.seq, "nObjects": len(changed), "nDeleted": len(deleted),
                "nCreated": sum(1 for c in changed.values() if c["new"])}
        return json.dumps({"from": from_seq, "to": doc.seq, "changed": {str(k): v for k, v in changed.items()},
                           "deleted": deleted, "uid": doc.Uid}, sort_keys=True).encode(), info

    def apply(self, doc, data, *, strict, record, adopt_seq, rederive_expressions=False):
        self.applies += 1
        if self.fail_next_apply is not None:
            exc, self.fail_next_apply = self.fail_next_apply, None
            raise exc
        cs = json.loads(data.decode())
        frm = cs["from"]
        changed = {int(k): v for k, v in cs["changed"].items()}
        if strict:
            if frm != doc.seq:
                raise ApiConflict(f"strict: base {frm} != {doc.seq}")
        else:
            for oid, c in changed.items():
                for prop in c["props"]:
                    if doc.prop_seq.get((oid, prop), 0) > frm:
                        raise ApiConflict(f"({oid},{prop}) changed on the target after {frm}")
                if c["new"] and (oid in doc.objects or any(o["name"] == c["name"] for o in doc.objects.values())):
                    raise ApiConflict(f"id or name collision for {oid}/{c['name']}")
        doc.ApplyingChangeSet = True
        saved = doc.recording
        doc.recording = bool(record)
        try:
            for oid in cs["deleted"]:
                if oid in doc.objects:
                    doc.delete(oid)
            for oid, c in sorted(changed.items()):
                if c["new"] and oid not in doc.objects:
                    doc.objects[oid] = {"name": c["name"], "type": c["type"], "props": {}}
                    doc.next_id = max(doc.next_id, oid + 1)
                    if record:
                        doc.created[oid] = doc._tick()
                for prop, value in c["props"].items():
                    doc.set(oid, prop, value)
                for prop in c["gone"]:
                    if prop in doc.objects[oid]["props"]:
                        doc.remove_prop(oid, prop)
        finally:
            doc.recording = saved
            doc.ApplyingChangeSet = False
        if not record and adopt_seq:
            doc.seq = cs["to"]
        return {"from": frm, "to": cs["to"], "nObjects": len(changed), "nDeleted": len(cs["deleted"]),
                "nCreated": sum(1 for c in changed.values() if c["new"])}

    def changed_objects(self, data):
        """As `changeset_api.changed_objects`: {name: carried properties} of a set that only changes existing objects."""
        try:
            cs = json.loads(data.decode())
        except (ValueError, UnicodeDecodeError):
            return None
        changed = cs["changed"].values()
        if cs["deleted"] or any(c["new"] or c["gone"] for c in changed):
            return None
        return {c["name"]: frozenset(c["props"]) for c in changed}

    def adopt_seq(self, doc, seq):
        doc.seq = seq
        doc.floor = max(doc.floor, seq) if doc.created == {} and doc.prop_seq == {} else doc.floor

    def object_digests(self, doc):
        return {oid: hashlib.sha256(json.dumps([o["name"], o["type"], o["props"]], sort_keys=True).encode()).hexdigest()
                for oid, o in doc.objects.items()}

    def save_snapshot(self, doc, path):
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"uid": doc.Uid, "next_id": doc.next_id,
                       "objects": {str(k): v for k, v in doc.objects.items()}}, handle, sort_keys=True)

    def open_snapshot(self, path, name):
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        doc = FakeDoc(data["uid"], name)
        doc.objects = {int(k): v for k, v in data["objects"].items()}
        doc.next_id = data["next_id"]
        self.opened.append(doc)
        return doc

    def new_blank(self, name, uid):
        doc = FakeDoc(uid, name)
        self.opened.append(doc)
        return doc

    def close(self, doc):
        self.closed.append(doc)

    @contextlib.contextmanager
    def transaction(self, doc, label):
        yield


def content(doc):
    return {oid: (o["name"], o["type"], dict(o["props"])) for oid, o in doc.objects.items()}
