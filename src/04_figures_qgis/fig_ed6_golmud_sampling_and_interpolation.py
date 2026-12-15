# -*- coding: utf-8 -*-
"""使用本机 PyQGIS 3.44 构建可编辑 QGIS 工程并导出含建筑区与河流水系的英文版图 10。"""
from __future__ import annotations

import math
import os
import sqlite3
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from osgeo import ogr, osr
from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsFillSymbol,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemMap,
    QgsLayoutItemScaleBar,
    QgsLayoutItemShape,
    QgsLayoutMeasurement,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsPrintLayout,
    QgsProject,
    QgsProperty,
    QgsRectangle,
    QgsRendererCategory,
    QgsRuleBasedLabeling,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)

BASE_DIR = Path(__file__).resolve().parent
CASE_DIR = BASE_DIR.parent
NET_GPKG = CASE_DIR / "格尔木连通路网40损失区划" / "格尔木连通路网40损失区划.gpkg"
CORE_GPKG = CASE_DIR / "格尔木道路40损失临界区划" / "格尔木道路40损失临界区划.gpkg"
DATA_DIR = BASE_DIR.parents[1] / "data"
PT_GPKG = Path(os.environ.get("GOLMUD_QGIS_DIR", str(DATA_DIR / "golmud_qgis"))) / "格尔木样点折减率.gpkg"
OSM_DIR = Path(os.environ.get("OSM_SHP_DIR", str(DATA_DIR / "osm_qinghai")))

OUT_GPKG = BASE_DIR / "格尔木图10_插值方法与建成区底图.gpkg"
OUT_QGZ = BASE_DIR / "格尔木图10_插值方法与建成区底图.qgz"
OUT_PNG = BASE_DIR / "补充图表" / "01_EN_Sample_Distribution_and_Interpolation_Methods.png"

CRS_CODE = 32646
FONT_FAMILY = "Times New Roman"
INK = "#172A3A"
SECONDARY = "#4F6070"


def _parse_gpkg_geom(blob: bytes):
    assert blob[:2] == b"GP"
    flags = blob[3]
    env_ind = (flags >> 1) & 0x07
    env_sizes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
    wkb = blob[8 + env_sizes[env_ind] :]
    endian = "<" if wkb[0] == 1 else ">"
    gtype = struct.unpack(endian + "I", wkb[1:5])[0] & 0xFF
    if gtype == 1:
        x, y = struct.unpack(endian + "dd", wkb[5:21])
        return "Point", [(x, y)]
    if gtype == 2:
        n = struct.unpack(endian + "I", wkb[5:9])[0]
        coords = [struct.unpack(endian + "dd", wkb[9 + 16 * i : 25 + 16 * i]) for i in range(n)]
        return "LineString", coords
    raise ValueError(f"Unsupported WKB type: {gtype}")


def _make_ct_4326_to_32646():
    src = osr.SpatialReference()
    src.ImportFromEPSG(4326)
    src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    dst = osr.SpatialReference()
    dst.ImportFromEPSG(CRS_CODE)
    dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return osr.CoordinateTransformation(src, dst)


def build_geopackage():
    """提取专题矢量与格尔木范围 OSM 建筑/水系底图，统一写入 EPSG:32646 GeoPackage。"""
    ogr.UseExceptions()
    if OUT_GPKG.exists():
        OUT_GPKG.unlink()

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(CRS_CODE)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = _make_ct_4326_to_32646()

    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(OUT_GPKG))

    # 1. roads_interp: 合并为 linear (197.04 km) 与 idw (109.18 km)
    lyr_roads = ds.CreateLayer("roads_interp", srs, ogr.wkbLineString, options=["SPATIAL_INDEX=YES"])
    for fn, ft in (("segment_id", ogr.OFTString), ("route", ogr.OFTString), ("method_group", ogr.OFTString), ("length_km", ogr.OFTReal)):
        lyr_roads.CreateField(ogr.FieldDefn(fn, ft))

    idw_used_ids: set[int] = set()
    with sqlite3.connect(NET_GPKG) as db:
        rows = db.execute(
            "SELECT segment_id, route, spatial_method, sample_ids, length_km, geom FROM ssp2_45"
        ).fetchall()
    lyr_roads.StartTransaction()
    for seg_id, route, sm, sids, lkm, blob in rows:
        _, coords = _parse_gpkg_geom(blob)
        if sm == "idw" and sids:
            idw_used_ids.update(int(x) for x in sids.split(",") if x.strip())
        group = "idw" if sm == "idw" else "linear"
        g = ogr.Geometry(ogr.wkbLineString)
        for x, y in coords:
            g.AddPoint(x, y)
        f = ogr.Feature(lyr_roads.GetLayerDefn())
        f["segment_id"] = seg_id
        f["route"] = route
        f["method_group"] = group
        f["length_km"] = float(lkm)
        f.SetGeometry(g)
        lyr_roads.CreateFeature(f)
    lyr_roads.CommitTransaction()

    # 2. sites_interp: 51 线性锚点 + 20 IDW 样点 = 71 个实际参与路网插值的样点
    lyr_sites = ds.CreateLayer("sites_interp", srs, ogr.wkbPoint, options=["SPATIAL_INDEX=YES"])
    for fn, ft in (("sample_id", ogr.OFTInteger), ("site_group", ogr.OFTString), ("site_label", ogr.OFTString)):
        lyr_sites.CreateField(ogr.FieldDefn(fn, ft))

    anchors: dict[int, tuple[float, float]] = {}
    with sqlite3.connect(CORE_GPKG) as db:
        for sid, blob in db.execute("SELECT sample_id, geom FROM sample_anchors"):
            _, coords = _parse_gpkg_geom(blob)
            anchors[int(sid)] = coords[0]

    site_records: list[tuple[int, str, float, float]] = []
    with sqlite3.connect(PT_GPKG) as db:
        for sid, lon, lat in db.execute("SELECT sample_id, longitude, latitude FROM ssp2_45_2055 ORDER BY sample_id"):
            sid = int(sid)
            pt_g = ogr.Geometry(ogr.wkbPoint)
            pt_g.AddPoint(float(lon), float(lat))
            pt_g.Transform(ct)
            ux, uy = pt_g.GetX(), pt_g.GetY()
            if sid in anchors:
                ax_p, ay_p = anchors[sid]
                assert math.hypot(ux - ax_p, uy - ay_p) <= 250.5
                site_records.append((sid, "linear", ax_p, ay_p))
            elif sid in idw_used_ids:
                site_records.append((sid, "idw", ux, uy))

    assert sum(1 for _, g, _, _ in site_records if g == "linear") == 51
    assert sum(1 for _, g, _, _ in site_records if g == "idw") == 20

    lyr_sites.StartTransaction()
    site_coords: dict[int, tuple[float, float]] = {}
    for sid, grp, x, y in site_records:
        site_coords[sid] = (x, y)
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint(x, y)
        f = ogr.Feature(lyr_sites.GetLayerDefn())
        f["sample_id"] = sid
        f["site_group"] = grp
        f["site_label"] = f"Site {sid}" if sid in (48, 49, 68) else ""
        f.SetGeometry(g)
        lyr_sites.CreateFeature(f)
    lyr_sites.CommitTransaction()

    # 3. 裁剪格尔木范围 OSM 底图（覆盖研究路网及周边 20+ km 缓冲）
    clip_box_4326 = (93.50, 36.12, 95.80, 37.28)
    ring = ogr.Geometry(ogr.wkbLinearRing)
    ring.AddPoint(clip_box_4326[0], clip_box_4326[1])
    ring.AddPoint(clip_box_4326[2], clip_box_4326[1])
    ring.AddPoint(clip_box_4326[2], clip_box_4326[3])
    ring.AddPoint(clip_box_4326[0], clip_box_4326[3])
    ring.AddPoint(clip_box_4326[0], clip_box_4326[1])
    clip_poly = ogr.Geometry(ogr.wkbPolygon)
    clip_poly.AddGeometry(ring)

    def copy_osm_layer(
        shp_name: str,
        out_name: str,
        geom_type: int,
        keep_fclasses: set[str] | None = None,
        keep_named_only: bool = False,
        keep_names: set[str] | None = None,
        min_area_m2: float = 0.0,
    ):
        src_ds = ogr.Open(str(OSM_DIR / shp_name))
        src_lyr = src_ds.GetLayer(0)
        src_lyr.SetSpatialFilter(clip_poly)
        dst_lyr = ds.CreateLayer(out_name, srs, geom_type, options=["SPATIAL_INDEX=YES"])
        dst_lyr.CreateField(ogr.FieldDefn("fclass", ogr.OFTString))
        dst_lyr.CreateField(ogr.FieldDefn("name", ogr.OFTString))
        dst_lyr.StartTransaction()
        cnt = 0
        for feat in src_lyr:
            fc = feat["fclass"] or ""
            nm = (feat["name"] or "").strip()
            if keep_fclasses is not None and fc not in keep_fclasses:
                continue
            if keep_named_only and not nm:
                continue
            if keep_names is not None and nm not in keep_names:
                continue
            geom = feat.GetGeometryRef()
            if geom is None:
                continue
            g = geom.Clone()
            g.Transform(ct)
            if min_area_m2 > 0.0 and g.GetArea() < min_area_m2:
                continue
            if geom_type == ogr.wkbMultiPolygon and g.GetGeometryType() == ogr.wkbPolygon:
                g = ogr.ForceToMultiPolygon(g)
            elif geom_type == ogr.wkbMultiLineString and g.GetGeometryType() == ogr.wkbLineString:
                g = ogr.ForceToMultiLineString(g)
            out_f = ogr.Feature(dst_lyr.GetLayerDefn())
            out_f["fclass"] = fc
            out_f["name"] = nm
            out_f.SetGeometry(g)
            dst_lyr.CreateFeature(out_f)
            cnt += 1
        dst_lyr.CommitTransaction()
        print(f"  Layer {out_name}: {cnt} features")

    copy_osm_layer(
        "gis_osm_water_a_free_1.shp",
        "water_bodies",
        ogr.wkbMultiPolygon,
        keep_fclasses={"water"},
        min_area_m2=5_000_000.0,
    )
    copy_osm_layer(
        "gis_osm_waterways_free_1.shp",
        "waterways",
        ogr.wkbMultiLineString,
        keep_fclasses={"river"},
        keep_named_only=True,
        keep_names={"格尔木河"},
    )
    copy_osm_layer(
        "gis_osm_landuse_a_free_1.shp",
        "built_up_areas",
        ogr.wkbMultiPolygon,
        keep_fclasses={"residential", "commercial", "industrial", "retail", "military"},
    )

    # 4. leader_lines: Site 48、Site 49 与 Site 68 引线
    s48_x, s48_y = site_coords[48]
    s49_x, s49_y = site_coords[49]
    s68_x, s68_y = site_coords[68]
    lyr_lead = ds.CreateLayer("leader_lines", srs, ogr.wkbLineString)
    lyr_lead.CreateField(ogr.FieldDefn("label", ogr.OFTString))
    for lbl, x0, y0, x1, y1 in (
        ("Site 48", s48_x, s48_y, s48_x + 2800, s48_y + 4800),
        ("Site 49", s49_x, s49_y, s49_x + 1500, s49_y - 5500),
        ("Site 68", s68_x, s68_y, s68_x - 2400, s68_y - 5200),
    ):
        g = ogr.Geometry(ogr.wkbLineString)
        g.AddPoint(x0, y0)
        g.AddPoint(x1, y1)
        f = ogr.Feature(lyr_lead.GetLayerDefn())
        f["label"] = lbl
        f.SetGeometry(g)
        lyr_lead.CreateFeature(f)

    # 5. map_labels: 可在 QGIS 中自由移动与旋转的英文标注图层
    lyr_lbl = ds.CreateLayer("map_labels", srs, ogr.wkbPoint)
    for fn, ft in (
        ("text", ogr.OFTString),
        ("kind", ogr.OFTString),
        ("font_size", ogr.OFTReal),
        ("angle", ogr.OFTReal),
    ):
        lyr_lbl.CreateField(ogr.FieldDefn(fn, ft))

    labels_spec = [
        ("Old Golmud–Mangnai Highway (former S318)", "road", 8.4, 22.0, 606500, 4050500),
        ("G215", "road", 8.5, -60.0, 685200, 4054800),
        ("North–South Rural Road", "road", 8.3, -90.0, 699600, 4047500),
        ("G3011 Liuyuan–Golmud Expressway", "road", 8.2, -64.0, 712500, 4082500),
        ("S105 Northern Connector", "road", 8.1, 14.0, 678500, 4022200),
        ("Golmud Urban Area", "urban", 8.0, 0.0, 659500, 4024000),
        ("Golmud River", "water", 8.0, -84.0, 664500, 4066500),
        ("Dabuxun Lake", "lake", 8.5, 28.0, 690500, 4095000),
        ("Site 48", "site", 8.2, 0.0, s48_x + 3600, s48_y + 6200),
        ("Site 49", "site", 8.2, 0.0, s49_x + 2000, s49_y - 7200),
        ("Site 68", "site", 8.2, 0.0, s68_x - 3200, s68_y - 6800),
    ]
    for txt, kind, fsz, ang, x, y in labels_spec:
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint(x, y)
        f = ogr.Feature(lyr_lbl.GetLayerDefn())
        f["text"] = txt
        f["kind"] = kind
        f["font_size"] = fsz
        f["angle"] = ang
        f.SetGeometry(g)
        lyr_lbl.CreateFeature(f)

    ds = None


def _text_format(size_pt: float, color: str, bold: bool = False, italic: bool = False, buffer_sz: float = 1.0):
    fmt = QgsTextFormat()
    font = QFont(FONT_FAMILY)
    font.setPointSizeF(size_pt)
    font.setBold(bold)
    font.setItalic(italic)
    fmt.setFont(font)
    fmt.setSize(size_pt)
    fmt.setColor(QColor(color))
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(buffer_sz)
    buf.setColor(QColor("#FFFFFF"))
    buf.setOpacity(0.92)
    fmt.setBuffer(buf)
    return fmt


def _add_label_rule(root_rule, label_name: str, filter_expr: str, size_pt: float, color: str, bold: bool = False, italic: bool = False):
    pal = QgsPalLayerSettings()
    pal.fieldName = "text"
    pal.enabled = True
    pal.placement = Qgis.LabelPlacement.OverPoint
    dd = pal.dataDefinedProperties()
    dd.setProperty(QgsPalLayerSettings.Property.LabelRotation, QgsProperty.fromField("angle"))
    pal.setDataDefinedProperties(dd)
    pal.setFormat(_text_format(size_pt, color, bold=bold, italic=italic, buffer_sz=1.05))
    rule = QgsRuleBasedLabeling.Rule(pal)
    rule.setDescription(label_name)
    rule.setFilterExpression(filter_expr)
    root_rule.appendChild(rule)


def _layout_label(layout, text: str, x: float, y: float, w: float, h: float, size: float, color: str = INK, bold: bool = False):
    item = QgsLayoutItemLabel(layout)
    item.setText(text)
    font = QFont(FONT_FAMILY)
    font.setPointSizeF(size)
    font.setBold(bold)
    item.setFont(font)
    item.setFontColor(QColor(color))
    item.setMargin(0)
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y))
    item.attemptResize(QgsLayoutSize(w, h))
    return item


def _layout_html_label(layout, html: str, x: float, y: float, w: float, h: float, size: float = 8.0, color: str = INK):
    item = QgsLayoutItemLabel(layout)
    item.setMode(QgsLayoutItemLabel.ModeHtml)
    item.setText(
        f"<div style=\"font-family:'{FONT_FAMILY}'; font-size:{size:.1f}pt; "
        f"color:{color}; margin:0; padding:0; line-height:1.15; white-space:nowrap;\">{html}</div>"
    )
    item.setMargin(0)
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y))
    item.attemptResize(QgsLayoutSize(w, h))
    return item


def _layout_rect(layout, x: float, y: float, w: float, h: float, fill: str, outline: str | None = None, outline_w: str = "0.16"):
    item = QgsLayoutItemShape(layout)
    item.setShapeType(QgsLayoutItemShape.Rectangle)
    sym = QgsFillSymbol.createSimple({
        "color": fill,
        "outline_style": "solid" if outline else "no",
        "outline_color": outline or fill,
        "outline_width": outline_w,
    })
    item.setSymbol(sym)
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y))
    item.attemptResize(QgsLayoutSize(w, h))
    return item


def _layout_circle(layout, cx: float, cy: float, diameter: float, fill: str, outline: str, outline_w: str):
    item = QgsLayoutItemShape(layout)
    item.setShapeType(QgsLayoutItemShape.Ellipse)
    sym = QgsFillSymbol.createSimple({
        "color": fill,
        "outline_style": "solid",
        "outline_color": outline,
        "outline_width": outline_w,
    })
    item.setSymbol(sym)
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(cx - diameter / 2.0, cy - diameter / 2.0))
    item.attemptResize(QgsLayoutSize(diameter, diameter))
    return item


def add_legend_box(layout):
    """在左上角空白区域构建无标题紧凑 6 项全英文图例（Times New Roman，k/p/n 斜体）。"""
    lx, ly = 6.0, 6.0
    box_w, box_h = 89.5, 36.2
    _layout_rect(layout, lx, ly, box_w, box_h, "#FFFFFF", "#D8E0E6", "0.22")

    rows_y = [ly + 2.8 + i * 5.2 for i in range(6)]
    tx = lx + 14.2

    # 1. 1D Linear Interpolation
    _layout_rect(layout, lx + 3.5, rows_y[0] + 1.80, 8.6, 0.95, "#1E5278")
    _layout_html_label(layout, "1D Linear Interpolation", tx, rows_y[0], 74, 4.8, 7.9)

    # 2. 2D IDW (k 和 p 斜体)
    _layout_rect(layout, lx + 3.5, rows_y[1] + 1.80, 8.6, 0.90, "#6C9E9A")
    _layout_html_label(layout, "2D Inverse Distance Weighting (IDW, <i>k</i> = 4, <i>p</i> = 2)", tx, rows_y[1], 74, 4.8, 7.9)

    # 3. Linear sites
    _layout_circle(layout, lx + 7.8, rows_y[2] + 2.2, 2.3, "#123B5A", "#FFFFFF", "0.25")
    _layout_html_label(layout, "Sites for 1D Linear Interpolation (<i>n</i> = 51)", tx, rows_y[2], 74, 4.8, 7.9)

    # 4. IDW sites
    _layout_circle(layout, lx + 7.8, rows_y[3] + 2.2, 2.4, "#FFFFFF", "#3F7C77", "0.45")
    _layout_html_label(layout, "Sites for 2D IDW (<i>n</i> = 20)", tx, rows_y[3], 74, 4.8, 7.9)

    # 5. Built-up Areas
    _layout_rect(layout, lx + 3.5, rows_y[4] + 0.90, 8.6, 2.7, "#CFD8E0", "#9EABB8", "0.18")
    _layout_html_label(layout, "Built-up Areas", tx, rows_y[4], 74, 4.8, 7.9)

    # 6. Major River & Lake
    _layout_rect(layout, lx + 3.5, rows_y[5] + 0.90, 8.6, 2.7, "#CBE4F2", "#7CB2D3", "0.18")
    _layout_rect(layout, lx + 3.5, rows_y[5] + 1.98, 8.6, 0.62, "#3E8BC0")
    _layout_html_label(layout, "Major River &amp; Lake", tx, rows_y[5], 74, 4.8, 7.9)


def build_qgis_project_and_export():
    """构建完整 QGIS 工程并导出 350 dpi 英文版图 10。"""
    qgs = QgsApplication([], True)
    qgis_prefix = os.environ.get("QGIS_PREFIX_PATH", "")
    if qgis_prefix:
        qgs.setPrefixPath(qgis_prefix, True)
    qgs.initQgis()
    try:
        project = QgsProject.instance()
        project.clear()
        crs = QgsCoordinateReferenceSystem(f"EPSG:{CRS_CODE}")
        project.setCrs(crs)
        project.setTitle("Golmud Fig 10 - Interpolation Methods with Built-up Areas & Rivers")

        def load_layer(layer_name: str, display_name: str):
            lyr = QgsVectorLayer(f"{OUT_GPKG.as_posix()}|layername={layer_name}", display_name, "ogr")
            assert lyr.isValid(), f"Invalid layer: {layer_name}"
            project.addMapLayer(lyr, True)
            return lyr

        # 按图层树从上到下添加（最顶层在最上方）
        lyr_labels = load_layer("map_labels", "Map Labels (EN)")
        lyr_leads = load_layer("leader_lines", "Site Leader Lines")
        lyr_sites = load_layer("sites_interp", "Sampling Sites (n = 71)")
        lyr_roads = load_layer("roads_interp", "Road Network Interpolation")
        lyr_built = load_layer("built_up_areas", "Built-up Areas (OSM)")
        lyr_waterways = load_layer("waterways", "Rivers & Waterways (OSM)")
        lyr_water_a = load_layer("water_bodies", "Lakes & Water Bodies (OSM)")

        # 样式 1：水体面
        lyr_water_a.renderer().setSymbol(
            QgsFillSymbol.createSimple({
                "color": "#CBE4F2",
                "outline_style": "solid",
                "outline_color": "#7CB2D3",
                "outline_width": "0.18",
            })
        )

        # 样式 2：仅保留主要河流线型
        lyr_waterways.renderer().setSymbol(
            QgsLineSymbol.createSimple({"line_color": "#3E8BC0", "line_width": "0.50", "capstyle": "round"})
        )

        # 样式 3：建成区（移除单体建筑后适当加深填充色保证清晰度）
        lyr_built.renderer().setSymbol(
            QgsFillSymbol.createSimple({
                "color": "#CFD8E0",
                "outline_style": "solid",
                "outline_color": "#9EABB8",
                "outline_width": "0.18",
            })
        )

        # 样式 5：研究路网二分类
        r_cats = [
            QgsRendererCategory(
                "linear",
                QgsLineSymbol.createSimple({
                    "line_color": "#1E5278",
                    "line_width": "0.95",
                    "capstyle": "round",
                    "joinstyle": "round",
                }),
                "1D Linear Interpolation",
            ),
            QgsRendererCategory(
                "idw",
                QgsLineSymbol.createSimple({
                    "line_color": "#6C9E9A",
                    "line_width": "0.88",
                    "capstyle": "round",
                    "joinstyle": "round",
                }),
                "2D Inverse Distance Weighting (IDW)",
            ),
        ]
        lyr_roads.setRenderer(QgsCategorizedSymbolRenderer("method_group", r_cats))

        # 样式 6：71 个样点二分类
        s_cats = [
            QgsRendererCategory(
                "linear",
                QgsMarkerSymbol.createSimple({
                    "name": "circle",
                    "color": "#123B5A",
                    "outline_color": "#FFFFFF",
                    "outline_width": "0.26",
                    "size": "2.15",
                }),
                "Sites for 1D Linear Interpolation (n = 51)",
            ),
            QgsRendererCategory(
                "idw",
                QgsMarkerSymbol.createSimple({
                    "name": "circle",
                    "color": "#FFFFFF",
                    "outline_color": "#3F7C77",
                    "outline_width": "0.46",
                    "size": "2.35",
                }),
                "Sites for 2D IDW (n = 20)",
            ),
        ]
        lyr_sites.setRenderer(QgsCategorizedSymbolRenderer("site_group", s_cats))

        # 样式 7：Site 引线
        lyr_leads.renderer().setSymbol(
            QgsLineSymbol.createSimple({"line_color": SECONDARY, "line_width": "0.32", "capstyle": "round"})
        )

        # 样式 8：透明点 + 规则标注
        lyr_labels.renderer().setSymbol(
            QgsMarkerSymbol.createSimple({"name": "circle", "color": "0,0,0,0", "outline_style": "no", "size": "0.1"})
        )
        root_rule = QgsRuleBasedLabeling.Rule(QgsPalLayerSettings())
        _add_label_rule(root_rule, "Road labels", "\"kind\" = 'road'", 8.3, INK, bold=True)
        _add_label_rule(root_rule, "Site labels", "\"kind\" = 'site'", 8.2, INK, bold=True)
        _add_label_rule(root_rule, "Urban label", "\"kind\" = 'urban'", 8.0, "#3D4B57", bold=False, italic=False)
        _add_label_rule(root_rule, "Water label", "\"kind\" = 'water'", 8.0, "#2B6E9E", bold=False, italic=True)
        _add_label_rule(root_rule, "Lake label", "\"kind\" = 'lake'", 8.5, "#2B6E9E", bold=False, italic=True)
        lyr_labels.setLabeling(QgsRuleBasedLabeling(root_rule))
        lyr_labels.setLabelsEnabled(True)

        # 构建 PrintLayout
        layout = QgsPrintLayout(project)
        layout.initializeDefaults()
        layout.setName("Fig10_English_Interpolation_Map")
        layout.renderContext().setDpi(350)
        layout.pageCollection().page(0).setPageSize(QgsLayoutSize(230, 146))

        map_item = QgsLayoutItemMap(layout)
        layout.addLayoutItem(map_item)
        map_item.attemptMove(QgsLayoutPoint(0, 0))
        map_item.attemptResize(QgsLayoutSize(230, 146))
        map_item.setCrs(crs)

        # 合并路网与样点边界并留适当边距
        extent = QgsRectangle(lyr_roads.extent())
        extent.combineExtentWith(lyr_sites.extent())
        w_ext = extent.width()
        h_ext = extent.height()
        vis_extent = QgsRectangle(
            extent.xMinimum() - 0.06 * w_ext,
            extent.yMinimum() - 0.09 * h_ext,
            extent.xMaximum() + 0.14 * w_ext,
            extent.yMaximum() + 0.09 * h_ext,
        )
        map_item.zoomToExtent(vis_extent)
        map_item.setLayers([lyr_labels, lyr_leads, lyr_sites, lyr_roads, lyr_built, lyr_waterways, lyr_water_a])
        map_item.setKeepLayerSet(True)
        map_item.setFrameEnabled(False)

        add_legend_box(layout)

        # 比例尺（左下角）
        scale = QgsLayoutItemScaleBar(layout)
        scale.setStyle("Single Box")
        scale.setLinkedMap(map_item)
        scale.setUnits(Qgis.DistanceUnit.Kilometers)
        scale.setUnitsPerSegment(10)
        scale.setNumberOfSegments(2)
        scale.setNumberOfSegmentsLeft(0)
        scale.setUnitLabel("km")
        scale.setHeight(1.35)
        sc_font = QFont(FONT_FAMILY)
        sc_font.setPointSizeF(7.5)
        scale.setFont(sc_font)
        layout.addLayoutItem(scale)
        scale.attemptMove(QgsLayoutPoint(7.5, 132.5))

        # 指北针（右上角）
        _layout_label(layout, "N", 218.5, 6.0, 7, 4.5, 9.0, bold=True)
        _layout_label(layout, "↑", 217.8, 10.0, 7, 8, 15.0, bold=True)

        assert project.layoutManager().addLayout(layout)
        assert project.write(str(OUT_QGZ)), f"Failed to write {OUT_QGZ}"

        if OUT_PNG.exists():
            OUT_PNG.unlink()
        settings = QgsLayoutExporter.ImageExportSettings()
        settings.dpi = 350
        settings.generateWorldFile = False
        code = QgsLayoutExporter(layout).exportToImage(str(OUT_PNG), settings)
        assert code == QgsLayoutExporter.Success, f"Export failed: {code}"
        print("Saved QGIS project:", OUT_QGZ)
        print("Exported PNG (350 dpi):", OUT_PNG)
    finally:
        qgs.exitQgis()


def main():
    print("Building GeoPackage...")
    build_geopackage()
    print("Building QGIS project & exporting PNG...")
    build_qgis_project_and_export()


if __name__ == "__main__":
    main()
