"""Extend the three existing Golmud point-loss maps to the selected connected roads."""
from collections import Counter, defaultdict
import csv
from itertools import pairwise
from math import isclose
from pathlib import Path
import runpy
import sqlite3

import numpy as np
from osgeo import ogr, osr
from pyproj import Transformer
from shapely import from_wkb
from shapely.geometry import Point
from shapely.ops import substring, transform

OUT = Path(__file__).resolve().parent
M = runpy.run_path(str(OUT / "step1_corridor_1d_interpolation.py"))
YEARS = M["YEARS"]
CASES = M["SCENARIOS"]
CRS = M["CRS"]
PKG = OUT / "格尔木连通路网40损失区划.gpkg"
MAX_GAP = M["MAX_GAP_M"]
CONTEXT_STEP = 1000.0
MATCH = 0.01
THRESHOLD = M["THRESHOLD_PERCENT"]
METHODS = {
    "paired": "同路相邻样点线性插值",
    "gap": "同路长间隔线性补全",
    "end": "同路端点延伸",
    "idw": "邻近4样点反距离平方加权（接点衔接）",
}
COLORS = M["CLASS_NAMES"]


def source_roads():
    package = M["SOURCES"] / "格尔木连通道路" / "格尔木连通道路.gpkg"
    projection = Transformer.from_crs(4326, CRS, always_xy=True)
    result = {}
    ds = ogr.Open(str(package))
    for source_kind in ("sample", "connection", "context"):
        for row in ds.GetLayerByName(source_kind):
            geographic = from_wkb(bytes(row.GetGeometryRef().ExportToWkb()))
            assert len(geographic.geoms) == 1
            g = transform(projection.transform, geographic.geoms[0])
            assert g.is_valid and g.length > 0
            result[row["route_key"]] = (row["route_name"], source_kind, g)
    assert len(result) == 17
    return result


def basis(sid):
    w = np.zeros(82)
    w[sid-1] = 1.0
    return w


def core_weights(anchors, position):
    measures = [item[0] for item in anchors]
    i = int(np.searchsorted(measures, position, side="right"))
    if i == 0:
        return basis(anchors[0][1])
    if i == len(anchors):
        return basis(anchors[-1][1])
    a, sid_a = anchors[i-1]
    b, sid_b = anchors[i]
    weight = (position-a)/(b-a)
    return (1-weight)*basis(sid_a) + weight*basis(sid_b)


def knots(values):
    result = []
    for s in sorted(values):
        if not result or s - result[-1] > 1.0e-5:
            result.append(s)
    return result


def core_series(line, anchors):
    stations = knots([0.0, line.length, *(distance for distance, _ in anchors)])
    return [(s, core_weights(anchors, s)) for s in stations]


def fallback_series(key, network, core, raw_points, xy, anchor):
    _, _, line = network[key]
    constraints = {}
    stations = [0.0, line.length, *np.arange(CONTEXT_STEP, line.length, CONTEXT_STEP)]
    for other_key, (_, _, other) in network.items():
        if key == other_key:
            continue
        junctions = []
        for xy_pair in (line.coords[0], line.coords[-1], other.coords[0], other.coords[-1]):
            p = Point(xy_pair)
            if line.distance(p) <= MATCH and other.distance(p) <= MATCH:
                junctions.append(p)
        for p in junctions:
            s = float(line.project(p))
            stations.append(s)
            if other_key in core:
                constraints[s] = core_weights(core[other_key], other.project(p))
    for s, sid in anchor:
        stations.append(s)
        constraints[s] = basis(sid)

    def weights(s):
        near = [u for u in constraints if abs(s-u) <= 1.0e-5]
        if near:
            return constraints[near[0]]
        p = line.interpolate(s)
        d2 = np.sum((xy - [p.x,p.y])**2, axis=1)
        nearest = np.argsort(d2, kind="stable")[:4]
        if d2[nearest[0]] < 1.0e-10:
            return basis(int(nearest[0])+1)
        out = np.zeros(len(raw_points))
        fractions = 1.0/d2[nearest]
        out[nearest] = fractions/fractions.sum()
        return out

    return [(s, weights(s)) for s in knots(stations)]


def coverage_type(key, core, middle):
    if key not in core:
        return "idw"
    pos = [s for s,_ in core[key]]
    i = int(np.searchsorted(pos, middle))
    if not 0 < i < len(pos):
        return "end"
    return "gap" if pos[i]-pos[i-1] > MAX_GAP else "paired"


def fraction_breaks(a, b):
    weights = [0.0, 1.0]
    for v1,v2 in zip(a.flat, b.flat, strict=True):
        if min(v1,v2) < THRESHOLD < max(v1,v2):
            weights.append(float((THRESHOLD-v1)/(v2-v1)))
    result = [0.0]
    for v in sorted(weights)[1:-1]:
        if v - result[-1] > 1e-9 and 1.0 - v > 1e-9:
            result.append(v)
    return result + [1.0]


def write_lines(path, rows):
    assert not path.exists(), path
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(CRS)
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    types = {str: ogr.OFTString, int: ogr.OFTInteger, float: ogr.OFTReal}
    for key, items in rows.items():
        layer = ds.CreateLayer(key, crs, ogr.wkbLineString, options=["SPATIAL_INDEX=YES"])
        for k,v in items[0][0].items():
            layer.CreateField(ogr.FieldDefn(k, types[type(v)]))
        layer.StartTransaction()
        for attrs,g in items:
            f = ogr.Feature(layer.GetLayerDefn())
            for k,v in attrs.items():
                f[k] = v
            f.SetGeometry(ogr.CreateGeometryFromWkb(g.wkb))
            layer.CreateFeature(f)
            f = None
        layer.CommitTransaction()
        assert layer.GetFeatureCount() == len(items)
    ds = None


def verify_preserved(old_path, records):
    ds = ogr.Open(str(old_path))
    for scenario, rows in records.items():
        current_by_route = defaultdict(list)
        for attrs, _ in rows:
            if attrs["spatial_method"] == "paired":
                current_by_route[attrs["route_key"]].append(attrs)
        prior = ds.GetLayerByName(scenario)
        for old in prior:
            center = (old["from_m"] + old["to_m"])/2
            located = [a for a in current_by_route[old["route_key"]]
                       if a["start_m"] - 1e-5 <= center <= a["end_m"] + 1e-5]
            assert any(a["time_class"] == old["time_class"] for a in located), old["segment_id"]
        assert isclose(sum(a["length_km"] for line in current_by_route.values() for a in line),
                       sum(f["length_km"] for f in prior), abs_tol=1.0e-8)


def main():
    ogr.UseExceptions()
    historic, _, points = M["read_sources"]()
    network = source_roads()
    xy = np.asarray([[points[s].x, points[s].y] for s in range(1,83)])
    historic_losses = np.asarray([[
        [historic[scenario, year][sid]["loss_percent"] for sid in range(1,83)]
        for year in YEARS] for scenario in CASES])
    core = {}
    matches = {}
    for key, (_, _, line) in network.items():
        allowed = M["ROUTE_IDS"].get(key, ())
        active = sorted((line.project(points[sid]),sid) for sid in allowed
                        if line.distance(points[sid]) <= M["MAX_OFFSET_M"])
        matches[key] = active
        if len(active) >= 2:
            core[key] = active
    assert len(core) == 4 and sum(len(v) for v in core.values()) == 51
    records = {k: [] for k in CASES}
    extents = []
    for key, (name, role, line) in network.items():
        series = (core_series(line, core[key]) if key in core
                  else fallback_series(key, network, core, points, xy, matches[key]))
        expected = sum(b-a for (a,_),(b,_) in pairwise(series))
        assert isclose(expected, line.length, abs_tol=1e-5)
        extents.append(line.length)
        for index, ((a_m, a_w), (b_m, b_w)) in enumerate(pairwise(series), 1):
            loss_a, loss_b = historic_losses@a_w, historic_losses@b_w
            # A determination uses the same spatial weights for all scenario/year values.
            assert np.isclose(a_w.sum(), 1) and np.isclose(b_w.sum(), 1)
            method = coverage_type(key, core, (a_m+b_m)/2)
            cuts = fraction_breaks(loss_a, loss_b)
            for part,(u,v) in enumerate(pairwise(cuts), 1):
                start_m = a_m+(b_m-a_m)*u
                end_m = a_m+(b_m-a_m)*v
                g = substring(line, start_m, end_m)
                assert g.geom_type == "LineString" and g.is_valid and g.length > 0
                center = (u+v)/2
                w = (1-center)*a_w+center*b_w
                source_ids = [int(i)+1 for i in np.flatnonzero(w > 1e-10)]
                weights = [f"{w[i-1]:.8f}" for i in source_ids]
                all_vals = historic_losses@w
                for j, (scenario, scenario_label) in enumerate(CASES.items()):
                    loss = all_vals[j]
                    cls, steps = M["classify"](loss)
                    evidence = [historic[scenario, year][sid] for year in YEARS[:steps] for sid in source_ids]
                    attr = dict(
                        segment_id=f"{key}_{index:03d}_{part:02d}", route_key=key, route=name, source_role=role,
                        scenario=scenario_label, start_m=float(start_m), end_m=float(end_m), length_km=g.length/1000,
                        time_class=cls, window=M["WINDOWS"][cls], spatial_method=method, method_note=METHODS[method],
                        sample_ids=",".join(map(str,source_ids)), sample_weights=",".join(weights),
                        salt_extrap=int(any("外推" in r["concentration_method"] for r in evidence)),
                        cycle_extrap=int(any(r["freeze_thaw"] > 225 for r in evidence)),
                        climate_flag=int(any("长期" in r["climate_flag"] for r in evidence)),
                        clipped=int(any(r["clip_flag"] not in ("—", "", None) for r in evidence)),
                        loss_2035=float(loss[0]), loss_2055=float(loss[1]), loss_2075=float(loss[2]),
                    )
                    assert all(0 <= x <= 100.00001 for x in loss)
                    for f in ((3*u+v)/4,(u+3*v)/4):
                        assert M["classify"](((1-f)*loss_a+f*loss_b)[j])[0] == cls
                    records[scenario].append((attr,g))
    length = sum(extents)/1000
    first = next(iter(records.values()))
    for rows in records.values():
        assert isclose(sum(attr["length_km"] for attr,_ in rows), length, abs_tol=1e-8)
        assert all(a["segment_id"] == b["segment_id"] and ga.equals_exact(gb,0)
                   for (a,ga),(b,gb) in zip(rows,first,strict=True))
    verify_preserved(PREVIOUS / "格尔木道路40损失临界区划.gpkg", records)
    write_lines(PKG, records)
    with sqlite3.connect(PKG) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
    summary = []
    for scenario,rows in records.items():
        for key in ("all", *network):
            eligible = [a for a,_ in rows if key == "all" or a["route_key"] == key]
            for cls in COLORS:
                same = [a for a in eligible if a["time_class"] == cls]
                summary.append(dict(
                    情景=CASES[scenario], 道路="合计" if key=="all" else network[key][0],
                    时间档=COLORS[cls], 公里=round(sum(a["length_km"] for a in same),6),
                    其中空间补全公里=round(sum(a["length_km"] for a in same if a["spatial_method"]!="paired"),6),
                    其中材料模型外推公里=round(sum(a["length_km"] for a in same if a["salt_extrap"] or a["cycle_extrap"]),6),
                ))
    with (OUT/"连通路网四情景分档里程.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    methods = Counter()
    for attrs,_ in first:
        methods[attrs["spatial_method"]] += attrs["length_km"]
    print("17 source routes; total km", round(length,6), "; segments / case:",len(first),"; methods",methods)
    for row in summary:
        if row["道路"] == "合计":
            print(row)


if __name__ == "__main__":
    main()
