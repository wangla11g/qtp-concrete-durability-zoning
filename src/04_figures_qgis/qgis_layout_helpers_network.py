"""Create four editable whole-network QGIS layouts from the zoning GeoPackage."""
from pathlib import Path
import runpy

from qgis.PyQt.QtGui import QColor
from qgis.core import (
    Qgis, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
    QgsLayerDefinition, QgsLayoutItemMap, QgsLayoutMeasurement, QgsLayoutPoint, QgsLayoutSize, QgsLineSymbol,
    QgsPrintLayout, QgsRectangle, QgsRendererCategory, QgsVectorLayer,
)

BASE = Path(__file__).resolve().parent
SOURCE_LAYOUT = BASE / "qgis_layout_helpers_corridor.py"
COMMON = runpy.run_path(str(SOURCE_LAYOUT))
CASES = COMMON["SCENARIOS"]
COLORS = COMMON["COLORS"]
GROUP = "格尔木连通路网｜40% 损失时间区划"
LAYOUT_SUFFIX = "｜连通路网40%损失时间区划"
PACKAGE = BASE / "格尔木连通路网40损失区划.gpkg"
LABEL = COMMON["label"]
RECT = COMMON["rect"]


def road_layers(project):
    group = project.layerTreeRoot().insertGroup(0, GROUP)
    layers = {}
    for code, name in CASES.items():
        layer = QgsVectorLayer(f"{PACKAGE.as_posix()}|layername={code}", name, "ogr")
        assert layer.isValid() and layer.featureCount()==263
        categories = []
        for value,(color,title) in COLORS.items():
            symbol = QgsLineSymbol.createSimple({
                "line_color":color, "line_width":"0.86", "line_style":"solid",
                "capstyle":"round", "joinstyle":"round",
            })
            categories.append(QgsRendererCategory(value,symbol,title))
        layer.setRenderer(QgsCategorizedSymbolRenderer("time_class",categories))
        for field, alias in {
            "route": "道路名称", "segment_id": "图段编号", "start_m": "起点里程（m）",
            "end_m": "终点里程（m）", "length_km": "图段长度（km）", "window": "预估年份区间",
            "loss_2035": "第10年折减率（%）", "loss_2055": "第30年折减率（%）",
            "loss_2075": "第50年折减率（%）", "method_note": "空间估算方法",
            "sample_ids": "采用样点", "sample_weights": "图段中点样点权重",
            "salt_extrap": "浓度模型外推", "cycle_extrap": "冻融次数模型外推",
            "climate_flag": "邻域含长期零值", "clipped": "样点结果存在限幅",
        }.items():
            layer.setFieldAlias(layer.fields().indexOf(field), alias)
        project.addMapLayer(layer,False)
        group.addLayer(layer).setExpanded(False)
        layers[code] = layer
    group.setIsMutuallyExclusive(True, 1)
    ok,message = QgsLayerDefinition.exportLayerDefinition(
        str(BASE/"格尔木连通路网四情景.qlr"),[group],Qgis.FilePathType.Relative,
    )
    assert ok,message
    return group,layers


def add_legend(layout):
    x,y = 14,33
    RECT(layout,x-2,y-2,71,37,"#FFFFFF","#DDE3E7")
    LABEL(layout,"首次达到 40% 损失的时段",x+2,y+0.2,66,6,9.5,bold=True)
    for i,(color,title) in enumerate(COLORS.values()):
        y_row = y+8.1+i*5.6
        RECT(layout,x+2,y_row+2.05,8.6,0.94,color)
        LABEL(layout,title,x+13,y_row,54,5.3,8.05)


def make_layout(project, scenario, layer, underlay, styles, crs, extent):
    name = f"{scenario}{LAYOUT_SUFFIX}"
    assert project.layoutManager().layoutByName(name) is None
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(name)
    layout.renderContext().setDpi(300)
    layout.pageCollection().page(0).setPageSize(QgsLayoutSize(230,155))
    map_box = QgsLayoutItemMap(layout)
    layout.addLayoutItem(map_box)
    map_box.attemptMove(QgsLayoutPoint(8,24))
    map_box.attemptResize(QgsLayoutSize(214,117))
    map_box.setCrs(crs)
    map_box.setLayers([layer, *underlay])
    map_box.setKeepLayerSet(True)
    map_box.setKeepLayerStyles(True)
    map_box.setLayerStyleOverrides(styles)
    map_box.zoomToExtent(extent)
    map_box.setFrameEnabled(True)
    map_box.setFrameStrokeColor(QColor("#D7DFE4"))
    map_box.setFrameStrokeWidth(QgsLayoutMeasurement(0.17))
    LABEL(layout,"格尔木研究路网的 40% 动弹性模量损失时间区划",8,4.6,214,10,16.2,bold=True)
    LABEL(layout,f"{scenario}   ·   2026 年起算   ·   10、30、50 年三个判定节点",
          8,15,214,6.2,8.8,COMMON["SECONDARY"])
    add_legend(layout)
    COMMON["add_scale"](layout,map_box)
    LABEL(layout,"N",210.5,28,7,4.2,8.5,bold=True)
    LABEL(layout,"↑",209.8,32,7,8,15,bold=True)
    LABEL(layout,"结果含无样点区段的空间估算及材料模型外推。底图 © OpenStreetMap contributors。",
          8,143,214,6,7.5,COMMON["SECONDARY"])
    assert project.layoutManager().addLayout(layout)
    return layout


def build(project, canvas=None):
    root = project.layerTreeRoot()
    assert root.findGroup(GROUP) is None
    base_names = ("采样主线","补充连接道路","G3011 柳格高速与互通",
                  "gis_osm_waterways_free_1","gis_osm_water_a_free_1","gis_osm_landuse_a_free_1")
    underlay = [COMMON["by_name"](project,name) for name in base_names]
    styles = COMMON["layout_base_styles"](underlay)
    group,layers = road_layers(project)
    source = QgsCoordinateReferenceSystem("EPSG:32646")
    extent = QgsRectangle(layers["ssp2_45"].extent())
    extent.scale(1.09)
    for code,scenario in CASES.items():
        make_layout(project,scenario,layers[code],underlay,styles,source,extent)
    if canvas is not None:
        previous = root.findGroup("格尔木道路｜40% 损失时间区划")
        if previous is not None:
            previous.setItemVisibilityChecked(False)
        bounds = QgsCoordinateTransform(source,canvas.mapSettings().destinationCrs(),project).transformBoundingBox(extent)
        canvas.setExtent(bounds)
        canvas.refresh()
    return group,layers
