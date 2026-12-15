"""Add editable QGIS layouts for all four damage-threshold scenarios."""
from pathlib import Path

from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (
    Qgis, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
    QgsFillSymbol, QgsLayerDefinition, QgsLayoutExporter, QgsLayoutItemLabel, QgsLayoutItemMap,
    QgsLayoutItemScaleBar, QgsLayoutItemShape, QgsLayoutMeasurement, QgsLayoutPoint, QgsLayoutSize, QgsLineSymbol, QgsMapLayerStyle,
    QgsPrintLayout, QgsProject, QgsRectangle, QgsRendererCategory, QgsVectorLayer,
)

BASE = Path(__file__).resolve().parent
PROJECT_NAME = "格尔木道路40损失临界区划"
PACKAGE = BASE / f"{PROJECT_NAME}.gpkg"
MAIN_GROUP = "格尔木道路｜40% 损失时间区划"
CASE_GROUP = "四种 SSP 情景"
SCENARIOS = {
    "ssp1_26": "SSP1-2.6", "ssp2_45": "SSP2-4.5",
    "ssp3_70": "SSP3-7.0", "ssp5_85": "SSP5-8.5",
}
COLORS = {
    "by10": ("#982A3D", "≤10 年（至 2035）"),
    "by30": ("#CA524A", ">10—30 年（2036—2055）"),
    "by50": ("#D48A30", ">30—50 年（2056—2075）"),
    "over50": ("#3F77A4", "至第 50 年未达到"),
}
GAP_COLOR = "#89959D"
INK = "#172A3A"
SECONDARY = "#4F6070"
FONT = "Microsoft YaHei UI"


def by_name(project, name):
    matching = [layer for layer in project.mapLayersByName(name) if layer.isValid()]
    assert len(matching) == 1, (name, len(matching))
    return matching[0]


def add_group(project):
    root = project.layerTreeRoot()
    assert not root.findGroup(MAIN_GROUP), "已有同名结果图层组"
    group = root.insertGroup(0, MAIN_GROUP)
    scenario_group = group.addGroup(CASE_GROUP)
    layers = {}
    for key, name in SCENARIOS.items():
        layer = QgsVectorLayer(f"{PACKAGE}|layername={key}", name, "ogr")
        assert layer.isValid() and layer.featureCount() == 122
        categories = []
        for cls, (color, title) in COLORS.items():
            for extrapolated, flag in ((False, "_model"), (True, "_ext")):
                symbol = QgsLineSymbol.createSimple({
                    "line_color": color,
                    "line_width": "0.84" if not extrapolated else "0.96",
                    "line_style": "solid" if not extrapolated else "dash",
                    "capstyle": "flat",
                    "joinstyle": "round",
                    "use_custom_dash": "1" if extrapolated else "0",
                    "customdash": "2.35;0.95",
                })
                categories.append(QgsRendererCategory(
                    cls + flag, symbol, title + (" · 含外推" if extrapolated else "")
                ))
        layer.setRenderer(QgsCategorizedSymbolRenderer("style_key", categories))
        for key_field, alias in {
            "segment_id": "路段编号", "route": "道路名称", "from_m": "起始沿线里程（m）",
            "to_m": "终止沿线里程（m）", "length_km": "图段长度（km）",
            "sample_from": "前侧样点", "sample_to": "后侧样点", "window": "到达年份区间",
            "loss_2035": "10 年折减率（%）", "loss_2055": "30 年折减率（%）", "loss_2075": "50 年折减率（%）",
            "salt_extrap": "盐浓度域外", "cycle_extrap": "循环次数域外",
            "climate_flag": "邻域含长期零值", "clipped": "原点位值触及限幅",
        }.items():
            layer.setFieldAlias(layer.fields().indexOf(key_field), alias)
        project.addMapLayer(layer, False)
        node = scenario_group.addLayer(layer)
        node.setExpanded(False)
        layers[key] = layer
    scenario_group.setIsMutuallyExclusive(True, 1)
    scenario_group.setExpanded(True)

    gap = QgsVectorLayer(f"{PACKAGE}|layername=coverage_gaps", "样点间隔大于 10 km", "ogr")
    assert gap.isValid() and gap.featureCount() == 2
    gap.renderer().setSymbol(QgsLineSymbol.createSimple({
        "line_color": GAP_COLOR, "line_width": "0.61", "line_style": "dot", "capstyle": "flat",
    }))
    project.addMapLayer(gap, False)
    group.addLayer(gap).setExpanded(False)

    anchors = QgsVectorLayer(f"{PACKAGE}|layername=sample_anchors", "51 个插值锚点（投影到路线）", "ogr")
    assert anchors.isValid() and anchors.featureCount() == 51
    project.addMapLayer(anchors, False)
    anchors_node = group.addLayer(anchors)
    anchors_node.setItemVisibilityChecked(False)
    anchors_node.setExpanded(False)
    ok, message = QgsLayerDefinition.exportLayerDefinition(
        str(BASE / "格尔木四情景道路区划.qlr"), [group], Qgis.FilePathType.Relative
    )
    assert ok, message
    return group, layers, gap


def label(layout, message, x, y, width, height, size, color=INK, bold=False):
    item = QgsLayoutItemLabel(layout)
    item.setText(message)
    font = QFont(FONT)
    font.setPointSizeF(size)
    font.setBold(bold)
    item.setFont(font)
    item.setFontColor(QColor(color))
    item.setMargin(0)
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y))
    item.attemptResize(QgsLayoutSize(width, height))
    return item


def rect(layout, x, y, width, height, color, outline=None):
    item = QgsLayoutItemShape(layout)
    item.setShapeType(QgsLayoutItemShape.Rectangle)
    symbol = QgsFillSymbol.createSimple({
        "color": color, "outline_style": "solid" if outline else "no",
        "outline_color": outline or color, "outline_width": "0.16",
    })
    item.setSymbol(symbol)
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y))
    item.attemptResize(QgsLayoutSize(width, height))


def add_legend(layout):
    left, top = 14, 33
    rect(layout, left-2, top-2, 72, 54.5, "#FFFFFF", "#DDE3E7")
    label(layout, "首次达到 40% 损失的时段", left+2, top+0.2, 67, 6, 9.5, bold=True)
    for i, (color, title) in enumerate(COLORS.values()):
        y = top+8.1+i*5.6
        rect(layout, left+2, y+2.05, 8.5, 0.94, color)
        label(layout, title, left+13, y, 55, 5.3, 8.05)
    y = top+30.9
    for dx in (0.0, 2.9, 5.8):
        rect(layout, left+2+dx, y+2.0, 2, 0.88, SECONDARY)
    label(layout, "彩色虚线 · 含浓度或循环外推", left+13, y, 57, 5.3, 7.85)
    y += 5.6
    for dx in (0.0, 2.2, 4.4, 6.6):
        rect(layout, left+2+dx, y+2.15, 1.0, 0.68, GAP_COLOR)
    label(layout, "灰色点线 · 样点间距超限", left+13, y, 57, 5.3, 7.85)
    y += 5.6
    rect(layout, left+2, y+2.15, 8.5, 0.45, "#7E8991")
    label(layout, "灰色实线 · 道路区位参照", left+13, y, 57, 5.3, 7.85)


def add_scale(layout, map_item):
    scale = QgsLayoutItemScaleBar(layout)
    scale.setStyle("Single Box")
    scale.setLinkedMap(map_item)
    scale.setUnits(Qgis.DistanceUnit.Kilometers)
    scale.setUnitsPerSegment(10)
    scale.setNumberOfSegments(2)
    scale.setNumberOfSegmentsLeft(0)
    scale.setUnitLabel("km")
    scale.setHeight(1.25)
    scale_font = QFont(FONT, 7)
    scale.setFont(scale_font)
    layout.addLayoutItem(scale)
    scale.attemptMove(QgsLayoutPoint(16, 128))


def layout_base_styles(base_layers):
    styles = {}
    lines = {
        "采样主线": ("#C2CBCF", "0.32"),
        "补充连接道路": ("#9DA8AF", "0.31"),
        "G3011 柳格高速与互通": ("#9DA8AF", "0.31"),
        "gis_osm_waterways_free_1": ("#90B4C4", "0.21"),
    }
    fill_colors = {"gis_osm_water_a_free_1": "#CEE2EB", "gis_osm_landuse_a_free_1": "#DDE1E4"}
    for source in base_layers:
        clone = source.clone()
        if source.name() in lines:
            color, width = lines[source.name()]
            symbol = QgsLineSymbol.createSimple({"line_color": color, "line_width": width})
        else:
            symbol = QgsFillSymbol.createSimple({
                "color": fill_colors[source.name()], "outline_style": "no",
            })
        clone.renderer().setSymbol(symbol)
        style = QgsMapLayerStyle()
        style.readFromLayer(clone)
        styles[source.id()] = style.xmlData()
    return styles


def create_layout(project, scenario, result, gaps, base_layers, base_styles, extent, crs):
    name = f"{scenario}｜40% 损失时间区划"
    assert project.layoutManager().layoutByName(name) is None
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(name)
    layout.renderContext().setDpi(300)
    layout.pageCollection().page(0).setPageSize(QgsLayoutSize(230, 155))
    map_item = QgsLayoutItemMap(layout)
    layout.addLayoutItem(map_item)
    map_item.attemptMove(QgsLayoutPoint(8, 24))
    map_item.attemptResize(QgsLayoutSize(214, 117))
    map_item.setCrs(crs)
    map_item.setLayers([result, gaps, *base_layers])
    map_item.setKeepLayerSet(True)
    map_item.setKeepLayerStyles(True)
    map_item.setLayerStyleOverrides(base_styles)
    map_item.zoomToExtent(extent)
    map_item.setFrameEnabled(True)
    map_item.setFrameStrokeColor(QColor("#D7DFE4"))
    map_item.setFrameStrokeWidth(QgsLayoutMeasurement(0.17))
    label(layout, "格尔木采样道路的 40% 动弹性模量损失时间区划", 8, 4.6, 214, 10, 16.2, bold=True)
    label(layout, f"{scenario}   ·   2026 年起算   ·   10、30、50 年三个判定节点",
          8, 15, 214, 6.2, 8.8, SECONDARY)
    add_legend(layout)
    add_scale(layout, map_item)
    label(layout, "N", 210.5, 28, 7, 4.2, 8.5, bold=True)
    label(layout, "↑", 209.8, 32, 7, 8, 15, bold=True)
    label(layout, "仅对有相邻样点支撑的道路作沿线线性插值。时间为模型估计区间。底图 © OpenStreetMap contributors。",
          8, 143, 214, 6, 7.45, SECONDARY)
    assert project.layoutManager().addLayout(layout)
    return layout


def export_map(layout, filename):
    settings = QgsLayoutExporter.ImageExportSettings()
    settings.dpi = 300
    settings.generateWorldFile = False
    code = QgsLayoutExporter(layout).exportToImage(str(filename), settings)
    assert code == QgsLayoutExporter.Success, (filename, code)


def build(project, output_dir, canvas=None):
    assert output_dir.is_dir()
    assert project.fileName(), "需要先加载现有出图工程"
    base_names = [
        "采样主线", "补充连接道路", "G3011 柳格高速与互通",
        "gis_osm_waterways_free_1", "gis_osm_water_a_free_1", "gis_osm_landuse_a_free_1",
    ]
    base_layers = [by_name(project, name) for name in base_names]
    base_styles = layout_base_styles(base_layers)
    group, result_layers, gap = add_group(project)
    crs = QgsCoordinateReferenceSystem("EPSG:32646")
    extent = QgsRectangle(result_layers["ssp2_45"].extent())
    highway = base_layers[2]
    context = QgsCoordinateTransform(highway.crs(), crs, project)
    reach = context.transformBoundingBox(highway.extent())
    extent.combineExtentWith(reach)
    extent.scale(1.09)
    for key, scenario in SCENARIOS.items():
        layout = create_layout(project, scenario, result_layers[key], gap, base_layers, base_styles, extent, crs)
        export_map(layout, output_dir / f"{scenario}_40损失时间区划.png")
    if canvas is not None:
        for old in project.layerTreeRoot().findGroups():
            if old.name().startswith("格尔木样点｜弹模折减率"):
                old.setItemVisibilityChecked(False)
        canvas.setExtent(QgsCoordinateTransform(crs, canvas.mapSettings().destinationCrs(), project).transformBoundingBox(extent))
        canvas.refresh()
    return group, result_layers
