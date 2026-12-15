# -*- coding: utf-8 -*-
"""使用本机 PyQGIS 3.44 生成四情景 2075 年样点相对动弹性模量折减率空间分布 2×2 组图（严格复用图 10 底图与倾斜标注）。"""
from __future__ import annotations

import os
import sqlite3
import struct
from pathlib import Path

os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

import pandas as pd
from PIL import Image, ImageDraw, ImageFont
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
BASE_GPKG = BASE_DIR / "格尔木图10_插值方法与建成区底图.gpkg"
XLSX_PATH = CASE_DIR / "格尔木82样点最终弹模折减率.xlsx"
PANEL_DIR = Path(os.environ.get("TMP_PANEL_DIR", str(BASE_DIR.parents[1] / "outputs" / "tmp_fig_ed7_panels")))
OUT_PNG = BASE_DIR / "补充图表" / "02_EN_Four_Scenario_Site_RDEM_Loss.png"

FONT_FAMILY = "Times New Roman"
INK = "#172A3A"

SCENARIOS = [
    ("SSP1-2.6", "ssp1_26", "(a) SSP1-2.6"),
    ("SSP2-4.5", "ssp2_45", "(b) SSP2-4.5"),
    ("SSP3-7.0", "ssp3_70", "(c) SSP3-7.0"),
    ("SSP5-8.5", "ssp5_85", "(d) SSP5-8.5"),
]

LOSS_BINS = [
    ("c0", "#2B6A99", "< 10%"),
    ("c1", "#64A8B5", "10%–20%"),
    ("c2", "#E5B353", "20%–40%"),
    ("c3", "#D15E42", "40%–60%"),
    ("c4", "#8C1D33", "≥ 60%"),
]


def _parse_pt(blob: bytes) -> tuple[float, float]:
    flags = blob[3]
    env_ind = (flags >> 1) & 0x07
    env_sizes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
    wkb = blob[8 + env_sizes[env_ind] :]
    endian = "<" if wkb[0] == 1 else ">"
    return struct.unpack(endian + "dd", wkb[5:21])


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


def _layout_circle(layout, cx: float, cy: float, diameter: float, fill: str, outline: str = "#FFFFFF", outline_w: str = "0.24"):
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


def _add_legend(layout):
    lx, ly = 5.5, 5.5
    box_w, box_h = 62.0, 48.0
    _layout_rect(layout, lx, ly, box_w, box_h, "#FFFFFF", "#D8E0E6", "0.22")
    _layout_label(layout, "RDEM Loss at 2075 (%)", lx + 3.0, ly + 2.2, 56.0, 4.8, 8.2, bold=True)

    rows_y = [ly + 8.4 + i * 4.75 for i in range(8)]
    tx = lx + 13.8
    for i, (_, color, text) in enumerate(LOSS_BINS):
        _layout_circle(layout, lx + 7.4, rows_y[i] + 2.0, 2.55, color)
        _layout_label(layout, text, tx, rows_y[i], 46.0, 4.4, 7.8)

    # 统一灰线表示道路
    _layout_rect(layout, lx + 3.4, rows_y[5] + 1.85, 8.2, 0.72, "#6C7A86")
    _layout_label(layout, "Road Network", tx, rows_y[5], 46.0, 4.4, 7.8)

    # 建成区
    _layout_rect(layout, lx + 3.4, rows_y[6] + 0.85, 8.2, 2.5, "#CFD8E0", "#9EABB8", "0.18")
    _layout_label(layout, "Built-up Areas", tx, rows_y[6], 46.0, 4.4, 7.8)

    # 主要河流与湖泊
    _layout_rect(layout, lx + 3.4, rows_y[7] + 0.85, 8.2, 2.5, "#CBE4F2", "#7CB2D3", "0.18")
    _layout_rect(layout, lx + 3.4, rows_y[7] + 1.80, 8.2, 0.56, "#3E8BC0")
    _layout_label(layout, "Major River & Lake", tx, rows_y[7], 46.0, 4.4, 7.8)


def _classify_loss(pct: float) -> str:
    if pct < 10.0:
        return "c0"
    if pct < 20.0:
        return "c1"
    if pct < 40.0:
        return "c2"
    if pct < 60.0:
        return "c3"
    return "c4"


def render_panels_and_composite():
    PANEL_DIR.mkdir(parents=True, exist_ok=True)
    assert BASE_GPKG.exists(), f"Missing {BASE_GPKG}"
    assert XLSX_PATH.exists(), f"Missing {XLSX_PATH}"

    with sqlite3.connect(BASE_GPKG) as db:
        site_xy = {
            sid: _parse_pt(blob)
            for sid, blob in db.execute("SELECT sample_id, geom FROM sites_interp")
        }

    df = pd.read_excel(XLSX_PATH, sheet_name="逐点折减率")
    d75 = df[(df["目标年"] == 2075) & (df["样点编号"].isin(site_xy))]

    qgs = QgsApplication([], True)
    qgs.initQgis()
    panel_paths = []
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
        lyr_roads = load_base("roads_interp")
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
        # 统一路网颜色（不再按插值方法区分）
        lyr_roads.renderer().setSymbol(
            QgsLineSymbol.createSimple({"line_color": "#6C7A86", "line_width": "0.68", "capstyle": "round", "joinstyle": "round"})
        )

        # 复用图 10 的倾斜路网/河流/湖泊/城区标注（不含典型样点文字）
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

        ext = QgsRectangle(lyr_roads.extent())
        ext.combineExtentWith(lyr_sites_ref.extent())
        w_ext, h_ext = ext.width(), ext.height()
        vis_ext = QgsRectangle(
            ext.xMinimum() - 0.06 * w_ext,
            ext.yMinimum() - 0.09 * h_ext,
            ext.xMaximum() + 0.14 * w_ext,
            ext.yMaximum() + 0.09 * h_ext,
        )

        for sc_name, code, title in SCENARIOS:
            sub = d75[d75["气候情景"] == sc_name].copy()
            sub["loss_pct"] = sub["最终弹模\n折减率"].astype(float) * 100.0
            sub = sub.sort_values("loss_pct", ascending=True)

            lyr_pts = QgsVectorLayer("Point?crs=EPSG:32646", f"sites_{code}", "memory")
            dp = lyr_pts.dataProvider()
            dp.addAttributes([QgsField("sample_id", QVariant.Int), QgsField("loss_class", QVariant.String)])
            lyr_pts.updateFields()

            feats = []
            for _, row in sub.iterrows():
                sid = int(row["样点编号"])
                x, y = site_xy[sid]
                f = QgsFeature(lyr_pts.fields())
                f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
                f["sample_id"] = sid
                f["loss_class"] = _classify_loss(float(row["loss_pct"]))
                feats.append(f)
            dp.addFeatures(feats)
            lyr_pts.updateExtents()

            cats = []
            for cls_key, col, lbl in LOSS_BINS:
                sym = QgsMarkerSymbol.createSimple({
                    "name": "circle",
                    "color": col,
                    "outline_color": "#FFFFFF",
                    "outline_width": "0.26",
                    "size": "2.60",
                })
                cats.append(QgsRendererCategory(cls_key, sym, lbl))
            lyr_pts.setRenderer(QgsCategorizedSymbolRenderer("loss_class", cats))
            project.addMapLayer(lyr_pts)

            layout = QgsPrintLayout(project)
            layout.initializeDefaults()
            layout.setName(f"FigSiteLoss_{code}")
            layout.renderContext().setDpi(300)
            layout.pageCollection().page(0).setPageSize(QgsLayoutSize(220, 140))

            map_item = QgsLayoutItemMap(layout)
            layout.addLayoutItem(map_item)
            map_item.attemptMove(QgsLayoutPoint(0, 0))
            map_item.attemptResize(QgsLayoutSize(220, 140))
            map_item.setCrs(crs)
            map_item.zoomToExtent(vis_ext)
            map_item.setLayers([lyr_labels, lyr_pts, lyr_roads, lyr_built, lyr_waterways, lyr_water_a])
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
            scale.setHeight(1.30)
            sc_font = QFont(FONT_FAMILY)
            sc_font.setPointSizeF(7.5)
            scale.setFont(sc_font)
            layout.addLayoutItem(scale)
            scale.attemptMove(QgsLayoutPoint(7.5, 126.5))

            _layout_label(layout, "N", 208.5, 5.5, 7, 4.5, 8.8, bold=True)
            _layout_label(layout, "↑", 207.8, 9.5, 7, 8, 14.5, bold=True)

            out_panel = PANEL_DIR / f"siteloss_{code}.png"
            if out_panel.exists():
                out_panel.unlink()
            settings = QgsLayoutExporter.ImageExportSettings()
            settings.dpi = 300
            settings.generateWorldFile = False
            res = QgsLayoutExporter(layout).exportToImage(str(out_panel), settings)
            assert res == QgsLayoutExporter.Success, f"Export failed for {code}: {res}"
            panel_paths.append((title, out_panel))
            print("Exported panel:", out_panel)
    finally:
        qgs.exitQgis()

    panels = []
    for title, p in panel_paths:
        with Image.open(p) as im:
            panels.append((title, im.convert("RGB")))

    pw, ph = panels[0][1].size
    margin_x = 40
    margin_top = 36
    margin_bottom = 36
    col_gap = 64
    label_h = 84
    row_gap = 52

    canvas_w = margin_x * 2 + pw * 2 + col_gap
    canvas_h = margin_top + label_h + ph + row_gap + label_h + ph + margin_bottom
    canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    font_path = os.environ.get("TIMES_BOLD_FONT", r"C:\Windows\Fonts\timesbd.ttf")
    assert os.path.exists(font_path), f"Missing font: {font_path}"
    font = ImageFont.truetype(font_path, 76)
    ink_rgb = (23, 42, 58)

    positions = [
        (margin_x, margin_top),
        (margin_x + pw + col_gap, margin_top),
        (margin_x, margin_top + label_h + ph + row_gap),
        (margin_x + pw + col_gap, margin_top + label_h + ph + row_gap),
    ]
    for (title, sub), (x, y) in zip(panels, positions):
        draw.text((x + 4, y + 4), title, fill=ink_rgb, font=font)
        canvas.paste(sub, (x, y + label_h))

    if OUT_PNG.exists():
        OUT_PNG.unlink()
    canvas.save(OUT_PNG, format="PNG", dpi=(300, 300))
    print("Exported composite site loss map:", OUT_PNG, canvas.size)


if __name__ == "__main__":
    render_panels_and_composite()
