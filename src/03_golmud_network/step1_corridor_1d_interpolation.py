"""Interpolate existing Golmud sample losses on supported road intervals."""
from collections import Counter, defaultdict
import csv
from itertools import pairwise
import json
import os
from math import isclose, isfinite
from pathlib import Path
import sqlite3

from osgeo import ogr, osr
from pyproj import Transformer
from shapely import from_wkb
from shapely.geometry import Point
from shapely.ops import substring, transform

OUTPUT = Path(__file__).resolve().parent
SOURCES = Path(os.environ.get("GOLMUD_QGIS_DIR", str(OUTPUT.parents[1] / "data" / "golmud_qgis")))
YEARS = (2035, 2055, 2075)
SCENARIOS = {
    "ssp1_26": "SSP1-2.6", "ssp2_45": "SSP2-4.5",
    "ssp3_70": "SSP3-7.0", "ssp5_85": "SSP5-8.5",
}
CLASS_NAMES = {
    "by10": "10年内达到", "by30": "10—30年达到",
    "by50": "30—50年达到", "over50": "至第50年未达到",
}
WINDOWS = {
    "by10": "2026—2035年", "by30": "2036—2055年",
    "by50": "2056—2075年", "over50": "至2075年末未达到",
}
ROUTE_IDS = {
    "west": set(range(49, 72)) | set(range(78, 83)),
    "g215": set(range(2, 15)),
    "east_local": set(range(29, 44)),
    "local_cross": {45, 46, 47, 48, 72, 73, 74, 75, 76, 77},
    "g109": {44},
    "s105": set(),
}
MAX_OFFSET_M = 250.0
MAX_GAP_M = 10_000.0
THRESHOLD_PERCENT = 40.0
CRS = 32646


def read_sources():
    case_rows = {}
    with sqlite3.connect(SOURCES / "格尔木样点折减率.gpkg") as db:
        db.row_factory = sqlite3.Row
        for scenario in SCENARIOS:
            for year in YEARS:
                rows = [dict(r) for r in db.execute(
                    f"SELECT * FROM {scenario}_{year} ORDER BY sample_id"
                )]
                assert [r["sample_id"] for r in rows] == list(range(1, 83))
                assert all(isfinite(r["loss_percent"]) and 0 <= r["loss_percent"] <= 100 for r in rows)
                case_rows[scenario, year] = {r["sample_id"]: r for r in rows}
    representative = case_rows["ssp2_45", 2055]
    for rows in case_rows.values():
        assert all(
            (r["longitude"], r["latitude"]) == (representative[k]["longitude"], representative[k]["latitude"])
            for k, r in rows.items()
        )
    projection = Transformer.from_crs(4326, CRS, always_xy=True)
    route_src = ogr.Open(str(SOURCES / "格尔木连通道路" / "格尔木连通道路.gpkg"))
    routes = {}
    for feature in route_src.GetLayerByName("sample"):
        raw = from_wkb(bytes(feature.GetGeometryRef().ExportToWkb()))
        assert raw.geom_type == "MultiLineString" and len(raw.geoms) == 1
        line = transform(projection.transform, raw.geoms[0])
        routes[feature["route_key"]] = (feature["route_name"], line)
    points = {
        sid: Point(projection.transform(r["longitude"], r["latitude"]))
        for sid, r in representative.items()
    }
    return case_rows, routes, points


def interpolate(start, end, weight):
    return (1.0 - weight) * start + weight * end


def classify(values):
    for index, value in enumerate(values):
        if value >= THRESHOLD_PERCENT:
            return ("by10", "by30", "by50")[index], index + 1
    return "over50", len(YEARS)


def all_boundary_weights(cases, first_id, second_id):
    weights = {0.0, 1.0}
    for scenario in SCENARIOS:
        for year in YEARS:
            rows = cases[scenario, year]
            a = rows[first_id]["loss_percent"]
            b = rows[second_id]["loss_percent"]
            if min(a, b) < THRESHOLD_PERCENT < max(a, b):
                weights.add((THRESHOLD_PERCENT - a) / (b - a))
    result = [0.0]
    for w in sorted(weights)[1:-1]:
        if w - result[-1] > 1e-9 and 1.0 - w > 1e-9:
            result.append(w)
    return result + [1.0]


def evidence(cases, scenario, from_id, to_id, used_years):
    rows = [cases[scenario, year][sid] for year in YEARS[:used_years] for sid in (from_id, to_id)]
    return {
        "salt_extrap": int(any("外推" in r["concentration_method"] for r in rows)),
        "cycle_extrap": int(any(r["freeze_thaw"] > 225 for r in rows)),
        "climate_flag": int(any("长期" in r["climate_flag"] for r in rows)),
        "early_cycle": int(any(r["freeze_thaw"] < 25 for r in rows)),
        "clipped": int(any(r["clip_flag"] not in ("—", "", None) for r in rows)),
    }


def export_gpkg(path, records, gaps, points):
    assert not path.exists()
    system = osr.SpatialReference()
    system.ImportFromEPSG(CRS)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))

    def export_layer(name, typ, items):
        layer = ds.CreateLayer(name, system, typ, options=["SPATIAL_INDEX=YES"])
        sample = next(iter(items))[0]
        kinds = {str: ogr.OFTString, int: ogr.OFTInteger, float: ogr.OFTReal}
        for field, value in sample.items():
            layer.CreateField(ogr.FieldDefn(field, kinds[type(value)]))
        layer.StartTransaction()
        for columns, geometry in items:
            feature = ogr.Feature(layer.GetLayerDefn())
            for key, value in columns.items():
                feature[key] = value
            feature.SetGeometry(ogr.CreateGeometryFromWkb(geometry.wkb))
            layer.CreateFeature(feature)
            feature = None
        layer.CommitTransaction()
        assert layer.GetFeatureCount() == len(items)

    for scenario_key, scenario_rows in records.items():
        export_layer(scenario_key, ogr.wkbLineString, scenario_rows)
    export_layer("coverage_gaps", ogr.wkbLineString, gaps)
    export_layer("sample_anchors", ogr.wkbPoint, points)
    ds = None


def write_csv(name, rows):
    with (OUTPUT / name).open("w", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    ogr.UseExceptions()
    cases, routes, points = read_sources()
    records = defaultdict(list)
    gap_features = []
    matches = []
    anchors_features = []
    coverage = defaultdict(Counter)
    distances = defaultdict(list)
    for key, (route_name, line) in routes.items():
        anchors = []
        for sample in sorted(ROUTE_IDS[key]):
            point = points[sample]
            along = float(line.project(point))
            offset = float(line.distance(point))
            accepted = offset <= MAX_OFFSET_M
            matches.append({
                "sample_id": sample, "route": route_name, "chainage_m": round(along, 1),
                "offset_m": round(offset, 1), "accepted": int(accepted),
                "reason": "符合路线归属和偏距" if accepted else "距道路中心线超过250米",
            })
            if accepted:
                anchors.append((along, sample))
        if len(anchors) < 2:
            continue
        for along, sample in anchors:
            attrs = {"sample_id": sample, "route": route_name, "route_key": key, "chainage_m": along}
            anchors_features.append((attrs, line.interpolate(along)))
        for (a_m, a_id), (b_m, b_id) in pairwise(sorted(anchors)):
            span = b_m - a_m
            assert span > 0.1
            distances[key].append(span)
            prefix = f"{key}_{a_id:02d}_{b_id:02d}"
            pair_fields = {"route_key": key, "route": route_name, "sample_from": a_id, "sample_to": b_id}
            if span > MAX_GAP_M:
                gap_features.append(({
                    "segment_id": prefix, **pair_fields,
                    "from_m": a_m, "to_m": b_m, "length_km": span/1000,
                    "reason": "相邻有效样点的沿线间距大于10公里",
                }, substring(line, a_m, b_m)))
                coverage[key]["gap_km"] += span/1000
                continue
            coverage[key]["evaluated_km"] += span/1000
            coverage[key]["pairs"] += 1
            weights = all_boundary_weights(cases, a_id, b_id)
            for part, (w0, w1) in enumerate(pairwise(weights), 1):
                midpoint = (w0 + w1) / 2
                start_m = interpolate(a_m, b_m, w0)
                end_m = interpolate(a_m, b_m, w1)
                geometry = substring(line, start_m, end_m)
                assert geometry.is_valid and geometry.length > 0
                for scenario in SCENARIOS:
                    raw = [(cases[scenario, y][a_id]["loss_percent"], cases[scenario, y][b_id]["loss_percent"]) for y in YEARS]
                    mid_losses = [interpolate(a, b, midpoint) for a, b in raw]
                    time_class, used_years = classify(mid_losses)
                    flags = evidence(cases, scenario, a_id, b_id, used_years)
                    category = time_class + ("_ext" if flags["salt_extrap"] or flags["cycle_extrap"] else "_model")
                    attrs = {
                        "segment_id": f"{prefix}_{part:02d}", **pair_fields, "scenario": SCENARIOS[scenario],
                        "from_m": start_m, "to_m": end_m, "length_km": geometry.length/1000,
                        "time_class": time_class, "class_name": CLASS_NAMES[time_class], "window": WINDOWS[time_class],
                        "style_key": category, **flags,
                        "nonmonotone": int(any(b + 1e-10 < a for a, b in pairwise(mid_losses))),
                    }
                    for (a, b), year, value in zip(raw, YEARS, mid_losses, strict=True):
                        attrs[f"loss_{year}"] = value
                        attrs[f"start_{year}"] = interpolate(a, b, w0)
                        attrs[f"end_{year}"] = interpolate(a, b, w1)
                    for w in ((3*w0+w1)/4,(w0+3*w1)/4):
                        sub = [interpolate(x, z, w) for x, z in raw]
                        assert classify(sub)[0] == time_class, (attrs["segment_id"], scenario)
                    records[scenario].append((attrs, geometry))
    baseline = next(iter(records.values()))
    for rows in records.values():
        assert len(rows) == len(baseline)
        assert all(a["segment_id"] == b["segment_id"] and ga.equals_exact(gb, 0)
                   for (a, ga), (b, gb) in zip(rows, baseline, strict=True))
    coverage_km = sum(values["evaluated_km"] for values in coverage.values())
    for rows in records.values():
        assert isclose(sum(a["length_km"] for a, _ in rows), coverage_km, abs_tol=1e-8)
    assert classify((40, 50, 70))[0] == "by10"
    assert classify((39, 40, 70))[0] == "by30"
    assert classify((39, 39, 40))[0] == "by50"
    assert classify((39, 39, 39))[0] == "over50"
    output_path = OUTPUT / "格尔木道路40损失临界区划.gpkg"
    export_gpkg(output_path, records, gap_features, anchors_features)
    reviewed = {row["sample_id"] for row in matches}
    for sid in sorted(points.keys() - reviewed):
        matches.append({
            "sample_id": sid, "route": "G3011 附近" if 18 <= sid <= 28 else "道路交会或过渡",
            "chainage_m": "", "offset_m": "", "accepted": 0,
            "reason": "未确认有同一路段的样点配对",
        })
    for row in matches:
        row["used_in_interpolation"] = int(row["sample_id"] in {
            a["sample_id"] for a, _ in anchors_features
        })
    assert len(matches) == 82
    write_csv("样点与评价道路匹配.csv", sorted(matches, key=lambda row: row["sample_id"]))
    summary = []
    for s, case_records in records.items():
        for key in (*coverage, "ALL"):
            rows = [a for a, _ in case_records if key in ("ALL", a["route_key"])]
            study = sum(a["length_km"] for a in rows)
            gap = sum(c["gap_km"] for c in coverage.values()) if key == "ALL" else coverage[key]["gap_km"]
            for category, name in CLASS_NAMES.items():
                group = [a for a in rows if a["time_class"] == category]
                km = sum(a["length_km"] for a in group)
                ext = sum(a["length_km"] for a in group if a["salt_extrap"] or a["cycle_extrap"])
                climate = sum(a["length_km"] for a in group if a["climate_flag"])
                summary.append({
                    "情景": SCENARIOS[s], "道路": routes[key][0] if key != "ALL" else "合计",
                    "时间档": name, "公里": round(km, 6),
                    "本道路可评价公里": round(study, 6),
                    "占可评价里程比例%": round(km/study*100, 3),
                    "其中含模型外推公里": round(ext, 6),
                    "其中邻域含长期零值公里": round(climate, 6),
                    "另有样点间距超限公里": round(gap, 6),
                })
    write_csv("四情景分档里程.csv", summary)
    with sqlite3.connect(output_path) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    print("Coverage", json.dumps({
        k: dict(v, gap_sensitivity_km={
            limit/1000: round(sum(x for x in distances[k] if x <= limit)/1000, 3)
            for limit in (8000,10000,12000)
        }) for k, v in coverage.items()
    }, ensure_ascii=False))
    print("Evaluated", round(coverage_km, 3), "km;", len(baseline), "common parts;",
          len(anchors_features), "anchors; gaps", len(gap_features))
    print("Total km by scenario and class", json.dumps([s for s in summary if s["道路"]=="合计"],ensure_ascii=False))
    print("Nonmonotone parts", {
        SCENARIOS[key]: sum(a["nonmonotone"] for a,_ in values) for key, values in records.items()
    })


if __name__ == "__main__":
    main()
