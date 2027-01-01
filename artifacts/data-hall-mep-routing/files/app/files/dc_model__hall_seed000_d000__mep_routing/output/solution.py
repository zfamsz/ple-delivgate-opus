import sys, json, os
import numpy as np
import ifcopenshell, ifcopenshell.api

OUT = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"
f = ifcopenshell.api.run("project.create_file", version="IFC4")
A = ifcopenshell.api
proj = A.run("root.create_entity", f, ifc_class="IfcProject", name="DC hall_seed000_d000")
A.run("unit.assign_unit", f, length={"is_metric": True, "raw": "MILLIMETRE"})
ctx = A.run("context.add_context", f, context_type="Model")
body = A.run("context.add_context", f, context_type="Model", context_identifier="Body",
             target_view="MODEL_VIEW", parent=ctx)
site = A.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
bld = A.run("root.create_entity", f, ifc_class="IfcBuilding", name="Data Hall 1")
sto = A.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="Level 0 (FFL 0)")
A.run("aggregate.assign_object", f, products=[site], relating_object=proj)
A.run("aggregate.assign_object", f, products=[bld], relating_object=site)
A.run("aggregate.assign_object", f, products=[sto], relating_object=bld)
BOX = []  # (name, kind, x0,x1,y0,y1,z0,z1)

def add(cls, ptype, name, x0, x1, y0, y1, z0, z1, rot=0.0, pset=None, kind=None, predef=None, objtype=None):
    cx, cy = (x0+x1)/2, (y0+y1)/2
    w, d = x1-x0, y1-y0
    e = A.run("root.create_entity", f, ifc_class=cls, name=name, predefined_type=predef)
    if objtype or ptype:
        e.ObjectType = objtype or ptype
    m = np.eye(4)
    c, s = np.cos(np.radians(rot)), np.sin(np.radians(rot))
    m[0, 0], m[0, 1], m[1, 0], m[1, 1] = c, -s, s, c
    m[0, 3], m[1, 3] = cx/1000.0, cy/1000.0
    A.run("geometry.edit_object_placement", f, product=e, matrix=m, is_si=False) if False else None
    A.run("geometry.edit_object_placement", f, product=e, matrix=m)
    pts = [(-w/2, -d/2), (w/2, -d/2), (w/2, d/2), (-w/2, d/2)]
    pl = f.createIfcPolyline([f.createIfcCartesianPoint(p) for p in pts+[pts[0]]])
    prof = f.createIfcArbitraryClosedProfileDef("AREA", None, pl)
    pos = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0., 0., float(z0))), None, None)
    sol = f.createIfcExtrudedAreaSolid(prof, pos, f.createIfcDirection((0., 0., 1.)), float(z1-z0))
    rep = f.createIfcShapeRepresentation(body, "Body", "SweptSolid", [sol])
    e.Representation = f.createIfcProductDefinitionShape(None, None, [rep])
    A.run("spatial.assign_container", f, products=[e], relating_structure=sto)
    if pset:
        for pn, props in pset.items():
            ps = A.run("pset.add_pset", f, product=e, name=pn)
            A.run("pset.edit_pset", f, pset=ps, properties=props)
    # world AABB (rot 0/90/180/270)
    if int(rot) % 180 == 0: BOX.append((name, kind, x0, x1, y0, y1, z0, z1))
    return e

# ---- room fit-out
_fp = {"Pset_DCM_AccessFloor": {"PanelThickness": 35.0, "TileGrid": 600.0, "PlenumDepth": 865.0}}
_cy = (8400, 16800); _ys = [0, 8100, 8700, 15600, 16200, 21000]
for _i in range(5):
    if _i % 2 == 0:
        add("IfcSlab", "AccessFloor", f"Access floor {_i}", 0, 27000, _ys[_i], _ys[_i+1], -35, 0, predef="FLOOR", pset=_fp, kind="floor")
    else:
        _xs = [0, 8100, 8700, 16500, 17100, 24900, 25500, 27000]
        for _k in range(0, 7, 2):
            add("IfcSlab", "AccessFloor", f"Access floor {_i}-{_k}", _xs[_k], _xs[_k+1], _ys[_i], _ys[_i+1], -35, 0, predef="FLOOR", pset=_fp, kind="floor")
for i, (cx, cy) in enumerate([(gx, gy) for gy in (8400, 15900) for gx in (8400, 16800, 25200)]):
    add("IfcColumn", None, f"Column {i+1}", cx-300, cx+300, cy-300, cy+300, -900, 3600, predef="COLUMN",
        pset={"Pset_DCM_Column": {"Width": 600.0, "Depth": 600.0, "FullClearHeight": True}}, kind="col")

# ---- rows
ROWS = {  # tag: (y0, firstcol, lastend, facing, seq)
 "A": (2400, 3, 19200, "SOUTH", "4C1 CU 3C1 N1 3C1 CU CA 6C1 SP CU 5C1"),
 "B": (5400, 3, 19800, "NORTH", "4C1 CU 5C1 2N1 CU CA 7C1 SP CU 5C1"),
 "C": (7800, 3, 19200, "SOUTH", "3C1 CU 6C1 2G CU CA N1 4C1 CU SP C1 2G 3C1"),
 "D": (10800, 3, 19800, "NORTH", "4C1 CU 3C1 2N1 2C1 CU CA 7C1 SP CU 5C1"),
 "E": (13200, 3, 19200, "SOUTH", "4C1 CU 5C1 N1 C1 CU CA 6C1 SP CU 5C1"),
 "F": (16200, 3, 19800, "NORTH", "4C1 CU 5C1 2G CU CA 2N1 5C1 SP 1G CU 4C1"),
}
W = {"C1": 600, "N1": 800, "CU": 600, "SP": 600, "G": 600}
crah_inrow = []
for tag, (y0, c0, xend, face, seq) in ROWS.items():
    toks = []
    for t in seq.split():
        n = 1
        i = 0
        while i < len(t) and t[i].isdigit(): i += 1
        if i: n = int(t[:i])
        toks += [(t[i:] if i else t)]*n
    x0 = c0*600
    fixed = sum(W.get(t, 0) for t in toks)
    ca = xend - x0 - fixed
    x = x0; rn = 0; cn = 0
    rot = 180.0 if face == "SOUTH" else 0.0
    for t in toks:
        w = ca if t == "CA" else W[t]
        if t in ("C1", "N1"):
            rn += 1
            typ = t
            add("IfcFurniture", "Rack", f"RACK-{tag}{rn:02d}", x, x+w, y0, y0+1200, 0, 2000, rot=rot, predef="USERDEFINED",
                kind="rack", pset={"Pset_DCM_Rack": {"Row": tag, "CabinetType": typ, "WidthMM": float(w), "DepthMM": 1200.0,
                  "HeightMM": 2000.0, "RU": 42, "FrontFacing": face, "KwPerCabinet": 8.0, "LoadKg": 1363.0}})
        elif t == "CU":
            cn += 1
            nm = f"CRAH-{tag}{cn:02d}"
            crah_inrow.append((nm, x, x+w, y0))
            add("IfcUnitaryEquipment", "CRAH", nm, x, x+w, y0, y0+1200, 0, 2000, rot=rot, predef="USERDEFINED",
                kind="crah", pset={"Pset_DCM_CRAH": {"Placement": "IN_ROW", "Row": tag, "CapacityKW": 50.0,
                  "AirflowM3h": 9000.0, "FrontFacing": face}})
        x += w
for k, (nm, cx0) in enumerate([("CRAH-01", 600), ("CRAH-02", 9000), ("CRAH-03", 16800), ("CRAH-04", 25200)]):
    add("IfcUnitaryEquipment", "CRAH", nm, cx0, cx0+1200, 0, 900, 0, 2000, rot=0.0, predef="USERDEFINED", kind="crah",
        pset={"Pset_DCM_CRAH": {"Placement": "PERIMETER", "CapacityKW": 100.0, "AirflowM3h": 20000.0, "FrontFacing": "NORTH"}})
PDU = [("PDU-01", "A", 35, 5, "SOUTH"), ("PDU-02", "B", 36, 10, "NORTH"), ("PDU-03", "C", 35, 14, "SOUTH"),
       ("PDU-04", "D", 36, 19, "NORTH"), ("PDU-05", "E", 35, 23, "SOUTH"), ("PDU-06", "F", 36, 28, "NORTH")]
for nm, row, c, r, face in PDU:
    x, y = c*600, (r-1)*600
    add("IfcElectricDistributionBoard", "PDU", nm, x, x+762, y, y+813, 0, 1959, rot=180.0 if face == "SOUTH" else 0.0,
        predef="USERDEFINED", kind="pdu",
        pset={"Pset_DCM_PDU": {"ServesRow": row, "RatingKVA": 225.0, "FrontFacing": face, "WorkingSpaceMM": 900.0,
                                "DedicatedSpaceHeightMM": 1800.0}})
# containment
for tag, rows, yc in (("CAC-BC", "B/C", 7200), ("CAC-DE", "D/E", 12600)):
    add("IfcBuildingElementProxy", "Containment", tag+" roof", 1800, 19800, yc-700, yc+700, 2000, 2055.5, kind="cont",
        pset={"Pset_DCM_Containment": {"Contains": rows, "RoofWidth": 1400.0, "RoofThickness": 55.5, "UndersideZ": 2000.0}})
    for side, xx in (("W", 1740), ("E", 19800)):
        add("IfcDoor", None, f"{tag} door {side}", xx, xx+60, yc-600, yc+600, 0, 2055.5, kind="cont", predef="DOOR")
# sprinklers
n = 0
for j in range(7):
    for i in range(9):
        n += 1
        x, y = 1500+3000*i, 1500+3000*j
        if abs(x-8400)<400 or abs(x-16800)<400 or abs(x-25200)<400:
            if abs(y-8400)<400 or abs(y-15900)<400: x += 600
        add("IfcFireSuppressionTerminal", "Sprinkler", f"SPK-C{n:02d}", x-25, x+25, y-25, y+25, 3575, 3600, predef="SPRINKLER",
            kind="spk", pset={"Pset_DCM_Sprinkler": {"DeflectorZ": 3575.0, "Type": "CEILING", "KeepClearBelowMM": 460.0}})
n = 0
for yc in (7200, 12600):
    for x in (2300, 4750, 7200, 9650, 11900, 14350, 16800, 19250):
        n += 1
        add("IfcFireSuppressionTerminal", "Sprinkler", f"SPK-A{n:02d}", x-25, x+25, yc-25, yc+25, 1890, 1945, predef="SPRINKLER",
            kind="spk", pset={"Pset_DCM_Sprinkler": {"DeflectorZ": 1890.0, "Type": "IN_AISLE", "KeepClearBelowMM": 460.0}})

# ---- routes (all in access-floor plenum, 3 tiers)
SX = 1200  # spine x, west service strip
HY = (4500, 9900, 15000)
XE = 17500
def seg(cls, pre, tag, nm, x0, x1, y0, y1, z0, z1, ps):
    e = add(cls, tag, nm, x0, x1, y0, y1, z0, z1, kind=tag, predef=pre, pset=ps)
# tray: 683 x 127, z -182..-55
tw, tz = 683/2, (-182, -55)
ps = {"Pset_DCM_Route": {"Service": "TELECOM", "ElevationBottomFF": -182.0, "ElevationTopFF": -55.0, "Tier": "UNDERFLOOR_UPPER",
      "Section": "683x127"}}
T = "CableTray"
seg("IfcCableCarrierSegment", "CABLETRAYSEGMENT", T, "CT spine", SX-tw, SX+tw, HY[0]-tw, HY[2]+tw, *tz, ps)
seg("IfcCableCarrierSegment", "CABLETRAYSEGMENT", T, "CT feeder", 0, SX-tw, 9900-tw, 9900+tw, *tz, ps)
for k, y in enumerate(HY):
    seg("IfcCableCarrierSegment", "CABLETRAYSEGMENT", T, f"CT header {k+1}", SX+tw, XE, y-tw, y+tw, *tz, ps)
# busway: 128 x 147, z -800..-653
bw, bz = 64, (-800, -653)
ps = {"Pset_DCM_Route": {"Service": "POWER", "ElevationBottomFF": -800.0, "ElevationTopFF": -653.0, "Tier": "UNDERFLOOR_LOWER",
      "Section": "128x147"}}
B = "Busway"
seg("IfcCableSegment", "BUSBARSEGMENT", B, "BW spine", SX-bw, SX+bw, HY[0]-bw, HY[2]+bw, *bz, ps)
seg("IfcCableSegment", "BUSBARSEGMENT", B, "BW feeder", 0, SX-bw, 9900-bw, 9900+bw, *bz, ps)
for k, y in enumerate(HY):
    seg("IfcCableSegment", "BUSBARSEGMENT", B, f"BW header {k+1}", SX+bw, XE, y-bw, y+bw, *bz, ps)
# CHW: OD 114.3 + 2x25.4 insulation = 165.1, centre z -400
pr = 165.1/2; pz = (-400-pr, -400+pr)
ps = {"Pset_DCM_Route": {"Service": "CHILLED_WATER", "ElevationBottomFF": pz[0], "ElevationTopFF": pz[1],
      "Tier": "UNDERFLOOR_MID", "OuterDiameterMM": 114.3, "InsulationMM": 25.4}}
P = "Pipe"
seg("IfcPipeSegment", "RIGIDSEGMENT", P, "CHW spine", SX-pr, SX+pr, 1000-pr, HY[2]+pr, *pz, ps)
seg("IfcPipeSegment", "RIGIDSEGMENT", P, "CHW feeder", 0, SX-pr, 9900-pr, 9900+pr, *pz, ps)
for k, y in enumerate(HY):
    seg("IfcPipeSegment", "RIGIDSEGMENT", P, f"CHW header {k+1}", SX+pr, XE, y-pr, y+pr, *pz, ps)
seg("IfcPipeSegment", "RIGIDSEGMENT", P, "CHW perimeter collector", SX+pr, 24800, 1000-pr, 1000+pr, *pz, ps)

# ---- optional clash self-check
if os.environ.get("DCCHECK"):
    bad = 0
    for i in range(len(BOX)):
        for j in range(i+1, len(BOX)):
            a, b = BOX[i], BOX[j]
            o = [min(a[3], b[3])-max(a[2], b[2]), min(a[5], b[5])-max(a[4], b[4]), min(a[7], b[7])-max(a[6], b[6])]
            if min(o) > 2:
                bad += 1; print("CLASH", a[0], b[0], o)
    print("clashes", bad, "boxes", len(BOX))
f.write(OUT)
