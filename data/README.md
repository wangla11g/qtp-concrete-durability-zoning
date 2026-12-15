# Data Directory Guide

Large third-party datasets are excluded from Git tracking via `.gitignore`. To reproduce the Golmud network analyses and QGIS figures locally, organize input files as follows (or point environment variables `GOLMUD_QGIS_DIR` and `OSM_SHP_DIR` to your existing paths):

- `data/golmud_qgis/`
  - `格尔木样点折减率.gpkg` (71 effective sampling sites and scenario RDEM loss predictions)
  - `格尔木连通道路/格尔木连通道路.gpkg` (306.22 km connected road network centerlines in EPSG:32646)
- `data/osm_qinghai/`
  - Geofabrik Qinghai shapefile bundle (`gis_osm_landuse_a_free_1.shp`, `gis_osm_water_a_free_1.shp`, `gis_osm_waterways_free_1.shp`, etc.)
- `data/raw/`
  - CMIP6 daily temperature forcing, HWSD v1.2, TP_LAKE_2020, and 131-lake hydrochemical survey datasets.
