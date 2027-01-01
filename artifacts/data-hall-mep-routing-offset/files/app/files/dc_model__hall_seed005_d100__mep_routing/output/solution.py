import sys, re, json, os
import numpy as np
import ifcopenshell, ifcopenshell.api, ifcopenshell.guid

OUT = sys.argv[1] if len(sys.argv) > 1 else "output/model.ifc"
f = ifcopenshell.file(schema="IFC4")
api = ifcopenshell.api
proj = api.run("root.create_entity", f, ifc_class="IfcProject", name="DC Hall seed005 d100")
api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "MILLIMETERS"})
ctx = api.run("context.add_context", f, context_type="Model")
body = api.run("context.add_context", f, context_type="Model", context_identifier="Body",
               target_view="MODEL_VIEW", parent=ctx)
site = api.run("root.create_entity", f, ifc_class="IfcSite", name="Site")
bld = api.run("root.create_entity", f, ifc_class="IfcBuilding", name="Building")
sto = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="Data Hall 1 L0")
api.run("aggregate.assign_object", f, products=[site], relating_object=proj)
api.run("aggregate.assign_object", f, products=[bld], relating_object=site)
api.run("aggregate.assign_object", f, products=[sto], relating_object=bld)

BOXES = []  # (cls, x0,x1,y0,y1,z0,z1)

def prof(pts):
    pl = f.create_entity("IfcPolyline", [f.create_entity("IfcCartesianPoint", [float(a), float(b)]) for a, b in pts + [pts[0]]])
    return f.create_entity("IfcArbitraryClosedProfileDef", "AREA", None, pl)

def make(cls, name, pts, z0, z1, ptype=None, objtype=None, psets=None, rot=0.0, track=None):
    e = api.run("root.create_entity", f, ifc_class=cls, name=name)
    if ptype: e.PredefinedType = ptype
    if objtype: e.ObjectType = objtype
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    loc = [(x - cx, y - cy) for x, y in pts]
    ax = f.create_entity("IfcAxis2Placement3D", f.create_entity("IfcCartesianPoint", [0., 0., 0.]))
    solid = f.create_entity("IfcExtrudedAreaSolid", prof(loc), ax,
                            f.create_entity("IfcDirection", [0., 0., 1.]), float(z1 - z0))
    rep = f.create_entity("IfcShapeRepresentation", body, "Body", "SweptSolid", [solid])
    e.Representation = f.create_entity("IfcProductDefinitionShape", None, None, [rep])
    c, s = np.cos(np.radians(rot)), np.sin(np.radians(rot))
    m = np.array([[c, -s, 0, cx / 1000.], [s, c, 0, cy / 1000.], [0, 0, 1, z0 / 1000.], [0, 0, 0, 1]])
    api.run("geometry.edit_object_placement", f, product=e, matrix=m)
    api.run("spatial.assign_container", f, products=[e], relating_structure=sto)
    if psets:
        for pn, props in psets.items():
            ps = api.run("pset.add_pset", f, product=e, name=pn)
            api.run("pset.edit_pset", f, pset=ps, properties=props)
    if track:
        # axis-aligned bbox after rotation (rot multiples of 90 only; footprint centred)
        w, d = max(xs) - min(xs), max(ys) - min(ys)
        if rot % 180: w, d = d, w
        BOXES.append((track, name, cx - w / 2, cx + w / 2, cy - d / 2, cy + d / 2, z0, z1))
    return e

def box(cls, name, x0, x1, y0, y1, z0, z1, **kw):
    return make(cls, name, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0, z1, **kw)

# ---- room (L shape) ----
W_W, E_W, H_W, H_E = 18600, 27000, 24000, 15600
Lp = [(0, 0), (E_W, 0), (E_W, H_E), (W_W, H_E), (W_W, H_W), (0, H_W)]
make("IfcSlab", "Structural slab", Lp, -800, -600, ptype="BASESLAB")
make("IfcSlab", "Access floor", Lp, -35, 0, ptype="FLOOR")
make("IfcSlab", "Ceiling slab", Lp, 3050, 3350, ptype="ROOF")

# columns 600 sq, full clear height
for i, cx in enumerate((7050, 14250, 21450)):
    for j, cy in enumerate((7050, 14250, 21450)):
        if cx > W_W and cy > H_E: continue
        if cx > W_W and False: continue
        if cx == 21450 and cy == 21450: continue
        box("IfcColumn", f"COL-{'ABC'[i]}{j+1}", cx - 300, cx + 300, cy - 300, cy + 300, 0, 3050,
            track="col", psets={"Pset_DCM_Column": {"GridX": "ABC"[i], "GridY": str(j + 1)}})

# ---- rows ----
ROWS = {
 "A": (1800, 3000, 1200, "SOUTH", "4C1 CU 4C1 N1 4C1 CU CA 7C1 SP CU 6C1"),
 "B": (1800, 5935, 1070, "NORTH", "4C2 CU 3C2 2- 2C2 2N2 CU CA 2C2 2- 3C2 CU SP 5C2 2-"),
 "C": (1800, 8400, 1200, "SOUTH", "4C1 CU 3C1 2- 2C1 CU 2C1 CA N1 2- 4C1 SP CU 4C1 2-"),
 "D": (1800, 11335, 1070, "NORTH", "5C2 CU 3C2 2N2 3C2 CU CA 8C2 SP CU 6C2"),
}
DIM = {"C1": (600, 1200), "C2": (600, 1070), "N1": (800, 1200), "N2": (800, 1070)}
ROT = {"SOUTH": 180.0, "NORTH": 0.0}
rowinfo = {}; crah_pos = []
for r, (x0, yc, dep, face, seq) in ROWS.items():
    x = x0; n = 0; cu = 0
    for tok in seq.split():
        m = re.match(r"(\d*)(.*)", tok); k = int(m.group(1) or 1); t = m.group(2)
        for _ in range(k):
            if t in DIM:
                w, d = DIM[t]; n += 1
                box("IfcFurniture", f"RACK-{r}{n:02d}", x, x + w, yc - d / 2, yc + d / 2, 0, 2000,
                    objtype="Rack", ptype="USERDEFINED", rot=ROT[face], track="rack",
                    psets={"Pset_DCM_Rack": {"Row": r, "Facing": face, "RU": 42, "CabinetType": t, "HeightMM": 2000.0}})
                x += w
            elif t == "CU":
                cu += 1
                box("IfcUnitaryEquipment", f"CRAH-{r}{cu:02d}", x, x + 600, yc - dep / 2 if False else yc - 600, yc + 600, 0, 2000,
                    ptype="USERDEFINED", objtype="CRAH", rot=ROT[face], track="crah",
                    psets={"Pset_DCM_CRAH": {"Tag": f"CRAH-{r}{cu:02d}", "Facing": face, "CapacitykW": 50.0}})
                crah_pos.append((x + 300, yc)); x += 600
            else:  # CA, SP, gap
                x += 600
    rowinfo[r] = (x0, x, yc)
# perimeter CRAHs
for i, cx in enumerate((1180, 9600, 17400, 25780)):
    box("IfcUnitaryEquipment", f"CRAH-0{i+1}", cx - 600, cx + 600, 0, 900, 0, 2000, ptype="USERDEFINED",
        objtype="CRAH", track="crah", rot=0.0,
        psets={"Pset_DCM_CRAH": {"Tag": f"CRAH-0{i+1}", "Facing": "NORTH", "CapacitykW": 100.0}})
    crah_pos.append((cx, 450))
# PDUs
for tag, (tx, ty, face) in {"PDU-01": (23400, 2400, "SOUTH"), "PDU-02": (22800, 5400, "NORTH"),
                            "PDU-03": (22200, 7800, "SOUTH"), "PDU-04": (24000, 10800, "NORTH")}.items():
    box("IfcElectricDistributionBoard", tag, tx, tx + 762, ty, ty + 813, 0, 1959, ptype="USERDEFINED",
        objtype="PDU", rot=ROT[face], track="pdu", psets={"Pset_DCM_PDU": {"Tag": tag, "Facing": face, "RatingkVA": 225.0}})
# containment roof (cut at columns), in-aisle heads
cuts = [(6750, 7350), (13950, 14550), (21150, 21750)]
xs = [1800]; segs = []; cur = 1800
for a, b in cuts:
    if a > 21600: break
    segs.append((cur, a)); cur = b
segs.append((cur, 21600))
segs = [s for s in segs if s[1] > s[0]]
for i, (a, b) in enumerate(segs):
    box("IfcBuildingElementProxy", f"CAC-BC-ROOF-{i+1}", a, b, 6370, 7900, 2000, 2055.5, objtype="ContainmentRoof", track="roof")
for i, hx in enumerate((2285, 4265, 6246, 7850, 10900, 13260, 15040, 16830, 18660, 20490)):
    box("IfcFireSuppressionTerminal", f"HEAD-AISLE-{i+1}", hx - 50, hx + 50, 7000, 7100, 1890, 2000,
        ptype="SPRINKLER", track="head")
# ceiling heads
k = 0
for j in range(10):
    for i in range(11):
        hx, hy = 1250 + 2500 * i, 1250 + 2500 * j
        if hx <= W_W or hy < H_E:
            if hx > W_W and hy > H_E: continue
            k += 1
            box("IfcFireSuppressionTerminal", f"HEAD-{k:03d}", hx - 50, hx + 50, hy - 50, hy + 50, 2965, 3050,
                ptype="SPRINKLER", track="head")

# ---- services ----
ZT = (2400, 2527); ZB = (2060, 2207); ZC = (2215, 2380)
TW, BW, CW = 683, 128, 165
def seg(svc, name, x0, x1, y0, y1):
    z = {"tray": ZT, "bus": ZB, "chw": ZC}[svc]
    cls, pt = {"tray": ("IfcCableCarrierSegment", "CABLETRAYSEGMENT"), "bus": ("IfcCableSegment", "BUSBARSEGMENT"),
               "chw": ("IfcPipeSegment", "RIGIDSEGMENT")}[svc]
    box(cls, name, x0, x1, y0, y1, z[0], z[1], ptype=pt, track=svc, objtype=svc,
        psets={"Pset_DCM_Service": {"Service": svc, "ElevationBottomMM": float(z[0]), "TopMM": float(z[1])}})
TX, BX, CX = 342, 1300, 1900
EY = 12470
seg("tray", "TRAY-trunk", TX - TW / 2, TX + TW / 2, 2600, 12600)
seg("bus", "BUS-trunk", BX - BW / 2, BX + BW / 2, 3646, EY + BW / 2)
seg("bus", "BUS-entry", 0, BX - BW / 2, EY - BW / 2, EY + BW / 2)
seg("chw", "CHW-trunk", CX - CW / 2, CX + CW / 2, 1418, EY + CW / 2)
seg("chw", "CHW-entry", 0, CX - CW / 2, EY - CW / 2, EY + CW / 2)
seg("chw", "CHW-perimeter", CX + CW / 2, 25780 + 100, 1500 - CW / 2, 1500 + CW / 2)
for r, (x0, x1, yc) in rowinfo.items():
    seg("tray", f"TRAY-{r}", TX + TW / 2, x1, yc - TW / 2, yc + TW / 2)
    seg("bus", f"BUS-{r}", BX + BW / 2, x1, yc + 710 - BW / 2, yc + 710 + BW / 2)
    seg("chw", f"CHW-{r}", CX + CW / 2, x1, yc - 555 - CW / 2, yc - 555 + CW / 2)

# ---- diagnostic clash check (not part of output) ----
def clash():
    bad = 0
    for i in range(len(BOXES)):
        a = BOXES[i]
        for j in range(i + 1, len(BOXES)):
            b = BOXES[j]
            if a[0] == b[0] and a[0] in ("tray", "bus", "chw", "rack", "head"): 
                if a[0] in ("rack", "head"): pass
                else: continue
            ov = [min(a[3], b[3]) - max(a[2], b[2]), min(a[5], b[5]) - max(a[4], b[4]), min(a[7], b[7]) - max(a[6], b[6])]
            if all(o > 2 for o in ov):
                bad += 1; print("CLASH", a[1], b[1], file=sys.stderr)
    return bad
if os.environ.get("DCM_DEBUG"): print("clashes", clash(), file=sys.stderr)

f.write(OUT)
rec = {"A-301 clear height 2600": "services kept below 2565 (deflector 3025 - 460); tiers tray 2400-2527, CHW 2215-2380, busway 2060-2207",
       "A-301 sprinkler standoff 460": "enforced: nothing above 2565 mm",
       "A-602 tray/busway separation 300": "horizontal offset 710 mm between row headers; vertical 193 at crossings (not 300)",
       "A-602 insulation 25 mm": "CHW modelled as 165 mm square envelope (DN100 OD 114.3 + 2x25.4 ... ~165)",
       "E-101 busway support 1500 max": "NOT applied (no supports modelled)",
       "E-101 PDU 1800 dedicated space": "no CHW over PDU footprints",
       "A-601 bay sequence": "CA token treated as 600 spare; 'n-' as n omitted 600 bays; row lengths approximate"}
json.dump(rec, open(os.path.join(os.path.dirname(os.path.abspath(OUT)), "reconciliation.json"), "w"), indent=1)
