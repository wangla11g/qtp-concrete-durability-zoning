# -*- coding: utf-8 -*-
"""使用本机 PyQGIS 3.44 生成全英文 Times New Roman 版四情景一致性空间分布图（严格复用新版图 10 底图与倾斜标注）。"""
from __future__ import annotations

import os
import sqlite3
import struct
from pathlib import Path

os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from osgeo import ogr  # noqa: F401
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsField,
    QgsFillSymbol,
    QgsGeometry,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemMap,
    QgsLayoutItemScaleBar,
    QgsLayoutItemShape,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsPrintLayout,
    QgsProject,
    QgsProperty,
    QgsRectangle,
    QgsRendererCategory,
    QgsRuleBasedLabeling,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
)

BASE_DIR = Path(__file__).resolve().parent
CASE_DIR = BASE_DIR.parent
NET_GPKG = CASE_DIR / "格尔木连通路网40损失区划" / "格尔木连通路网40损失区划.gpkg"
BASE_GPKG = BASE_DIR / "格尔木图10_插值方法与建成区底图.gpkg"
OUT_PNG = BASE_DIR / "补充图表" / "07_EN_Scenario_Consistency_Map.png"

FONT_FAMILY = "Times New Roman"
INK = "#172A3A"

CONS_CLASSES = [
    ("c1", "#8E2D32", "0.98", "All 4 scenarios: 11–30 yr (22.5 km)"),
    ("c2", "#DDA043", "0.90", "All 4 scenarios: 31–50 yr (74.1 km)"),
    ("c3", "#97B3C4", "0.84", "All 4 scenarios: > 50 yr (181.6 km)"),
    ("c4", "#43688B", "0.98", "All ≤ 50 yr, tier varies (13.4 km)"),
    ("c5", "#8C5088", "0.98", "50-yr exceedance varies (14.6 km)"),
]


def _parse_line_coords(blob: bytes) -> list[tuple[float, float]]:
    flags = blob[3]
    env_ind = (flags >> 1) & 0x07
    env_sizes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
    wkb = blob[8 + env_sizes[env_ind] :]
    endian = "<" if wkb[0] == 1 else ">"
    n = struct.unpack(endian + "I", wkb[5:9])[0]
    return [struct.unpack(endian + "dd", wkb[9 + 16 * i : 25 + 16 * i]) for i in range(n)]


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


def _add_label_rule(root_rule, desc: str, expr: str, size_pt: float, color: str, bold: bool = False, italic: bool = False):
    pal = QgsPalLayerSettings()
    pal.fieldName = "text"
    pal.enabled = True
    pal.placement = Qgis.LabelPlacement.OverPoint
    dd = pal.dataDefinedProperties()
    dd.setProperty(QgsPalLayerSettings.Property.LabelRotation, QgsProperty.fromField("angle"))
    pal.setDataDefinedProperties(dd)
    pal.setFormat(_text_format(size_pt, color, bold=bold, italic=italic, buffer_sz=1.05))
    rule = QgsRuleBasedLabeling.Rule(pal)
    rule.setDescription(desc)
    rule.setFilterExpression(expr)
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


def _layout_rect(layout, x: float, y: float, w: float, h: float, fill: str, outline: str | None = None, outline_w: str = "0.18"):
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


def _add_legend(layout):
    """左上角空白区构建无标题紧凑 7 项英文图例（Times New Roman）。"""
    lx, ly = 6.0, 6.0
    box_w, box_h = 74.0, 41.0
    _layout_rect(layout, lx, ly, box_w, box_h, "#FFFFFF", "#D8E0E6", "0.22")

    rows_y = [ly + 2.8 + i * 5.15 for i in range(7)]
    tx = lx + 14.0
    for i, (_, color, _, label_txt) in enumerate(CONS_CLASSES):
        _layout_rect(layout, lx + 3.4, rows_y[i] + 1.80, 8.6, 1.00, color)
        _layout_label(layout, label_txt, tx, rows_y[i], 58.0, 4.6, 8.0)

    _layout_rect(layout, lx + 3.4, rows_y[5] + 0.90, 8.6, 2.6, "#CFD8E0", "#9EABB8", "0.18")
    _layout_label(layout, "Built-up Areas", tx, rows_y[5], 58.0, 4.6, 8.0)

    _layout_rect(layout, lx + 3.4, rows_y[6] + 0.90, 8.6, 2.6, "#CBE4F2", "#7CB2D3", "0.18")
    _layout_rect(layout, lx + 3.4, rows_y[6] + 1.92, 8.6, 0.60, "#3E8BC0")
    _layout_label(layout, "Major River & Lake", tx, rows_y[6], 58.0, 4.6, 8.0)


def render_consistency_map():
    assert NET_GPKG.exists(), f"Missing {NET_GPKG}"
    assert BASE_GPKG.exists(), f"Missing {BASE_GPKG}"

    segs: dict[int, dict] = {}
    with sqlite3.connect(NET_GPKG) as db:
        for sc in ("ssp1_26", "ssp2_45", "ssp3_70", "ssp5_85"):
            for sid, tc, blob in db.execute(f'SELECT segment_id, time_class, geom FROM "{sc}"'):
                rec = segs.setdefault(sid, {"coords": None, "classes": set()})
                rec["classes"].add(tc)
                if rec["coords"] is None:
                    rec["coords"] = _parse_line_coords(blob)

    qgs = QgsApplication([], True)
    qgs.initQgis()
    try:
        project = QgsProject.instance()
        crs = QgsCoordinateReferenceSystem("EPSG:32646")
        project.setCrs(crs)

        def load_base(name: str):
            lyr = QgsVectorLayer(f"{BASE_GPKG.as_posix()}|layername={name}", name, "ogr")
            assert lyr.isValid(), f"Invalid base layer: {name}"
            project.addMapLayer(lyr)
            return lyr

        lyr_water_a = load_base("water_bodies")
        lyr_waterways = load_base("waterways")
        lyr_built = load_base("built_up_areas")
        lyr_sites_ref = load_base("sites_interp")
        lyr_labels = load_base("map_labels")

        lyr_water_a.renderer().setSymbol(
            QgsFillSymbol.createSimple({"color": "#CBE4F2", "outline_color": "#7CB2D3", "outline_width": "0.18"})
        )
        lyr_waterways.renderer().setSymbol(
            QgsLineSymbol.createSimple({"line_color": "#3E8BC0", "line_width": "0.50", "capstyle": "round"})
        )
        lyr_built.renderer().setSymbol(
            QgsFillSymbol.createSimple({"color": "#CFD8E0", "outline_color": "#9EABB8", "outline_width": "0.18"})
        )

        # 构建 5 类一致性路网内存层
        lyr_cons = QgsVectorLayer("LineString?crs=EPSG:32646", "consistency_roads", "memory")
        dp = lyr_cons.dataProvider()
        dp.addAttributes([QgsField("segment_id", QVariant.String), QgsField("cons_class", QVariant.String)])
        lyr_cons.updateFields()

        order_rank = {"c3": 0, "c2": 1, "c1": 2, "c4": 3, "c5": 4}
        pending = []
        for sid, rec in segs.items():
            vals = rec["classes"]
            if vals == {"by30"}:
                cls = "c1"
            elif vals == {"by50"}:
                cls = "c2"
            elif vals == {"over50"}:
                cls = "c3"
            elif "over50" not in vals:
                cls = "c4"
            else:
                cls = "c5"
            pending.append((order_rank[cls], sid, cls, rec["coords"]))
        pending.sort(key=lambda r: r[0])

        feats = []
        for _, sid, cls, coords in pending:
            f = QgsFeature(lyr_cons.fields())
            f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y in coords]))
            f["segment_id"] = sid
            f["cons_class"] = cls
            feats.append(f)
        ok, _ = dp.addFeatures(feats)
        assert ok, "Failed to add consistency features"
        lyr_cons.updateExtents()
        assert lyr_cons.featureCount() == 263, f"Expected 263 features, got {lyr_cons.featureCount()}"

        cats = []
        for key, color, lw, lbl_txt in CONS_CLASSES:
            sym = QgsLineSymbol.createSimple({
                "line_color": color,
                "line_width": lw,
                "capstyle": "round",
                "joinstyle": "round",
            })
            cats.append(QgsRendererCategory(key, sym, lbl_txt))
        lyr_cons.setRenderer(QgsCategorizedSymbolRenderer("cons_class", cats))
        project.addMapLayer(lyr_cons)

        # 复用新版图 10 的倾斜路线/河流/湖泊/城区标注（不含典型样点）
        lyr_labels.renderer().setSymbol(
            QgsMarkerSymbol.createSimple({"name": "circle", "color": "0,0,0,0", "outline_style": "no", "size": "0.1"})
        )
        root_rule = QgsRuleBasedLabeling.Rule(QgsPalLayerSettings())
        _add_label_rule(root_rule, "Road labels", "\"kind\" = 'road'", 8.3, INK, bold=True)
        _add_label_rule(root_rule, "Urban label", "\"kind\" = 'urban'", 8.0, "#3D4B57", bold=False, italic=False)
        _add_label_rule(root_rule, "Water label", "\"kind\" = 'water'", 8.0, "#2B6E9E", bold=False, italic=True)
        _add_label_rule(root_rule, "Lake label", "\"kind\" = 'lake'", 8.5, "#2B6E9E", bold=False, italic=True)
        lyr_labels.setLabeling(QgsRuleBasedLabeling(root_rule))
        lyr_labels.setLabelsEnabled(True)

        layout = QgsPrintLayout(project)
        layout.initializeDefaults()
        layout.setName("Fig17_Consistency_Map")
        layout.renderContext().setDpi(350)
        layout.pageCollection().page(0).setPageSize(QgsLayoutSize(230, 146))

        map_item = QgsLayoutItemMap(layout)
        layout.addLayoutItem(map_item)
        map_item.attemptMove(QgsLayoutPoint(0, 0))
        map_item.attemptResize(QgsLayoutSize(230, 146))
        map_item.setCrs(crs)

        ext = QgsRectangle(lyr_cons.extent())
        ext.combineExtentWith(lyr_sites_ref.extent())
        w_ext, h_ext = ext.width(), ext.height()
        vis_ext = QgsRectangle(
            ext.xMinimum() - 0.06 * w_ext,
            ext.yMinimum() - 0.09 * h_ext,
            ext.xMaximum() + 0.14 * w_ext,
            ext.yMaximum() + 0.09 * h_ext,
        )
        map_item.zoomToExtent(vis_ext)
        map_item.setLayers([lyr_labels, lyr_cons, lyr_built, lyr_waterways, lyr_water_a])
        map_item.setKeepLayerSet(True)
        map_item.setFrameEnabled(False)

        _add_legend(layout)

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

        _layout_label(layout, "N", 218.5, 6.0, 7, 4.5, 9.0, bold=True)
        _layout_label(layout, "↑", 217.8, 10.0, 7, 8, 15.0, bold=True)

        if OUT_PNG.exists():
            OUT_PNG.unlink()
        settings = QgsLayoutExporter.ImageExportSettings()
        settings.dpi = 350
        settings.generateWorldFile = False
        code = QgsLayoutExporter(layout).exportToImage(str(OUT_PNG), settings)
        assert code == QgsLayoutExporter.Success, f"Export failed: {code}"
        print("Exported consistency map (350 dpi):", OUT_PNG)
    finally:
        qgs.exitQgis()


if __name__ == "__main__":
    render_consistency_map()
