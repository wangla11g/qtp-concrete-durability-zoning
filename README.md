# Dynamic shifting salt and freeze–thaw durability risks for Qinghai–Tibet Plateau concrete infrastructure

Code repository accompanying the manuscript *"Dynamic shifting salt and freeze–thaw durability risks for Qinghai–Tibet Plateau concrete infrastructure"* (Lang Wang, Xiang-Lin Gu, Wei-Ping Zhang, Zhi-Lu Jiang, Qian-Qian Yu* & Alex Lamb).

---

## Repository structure

```text
qtp-concrete-durability-zoning/
├── README.md
├── LICENSE
├── CITATION.cff
├── requirements.txt
├── .gitignore
├── data/
│   └── README.md
└── src/
    ├── 01_plateau_zoning/
    │   └── README.md                         # Placeholder for plateau-wide CMIP6 + HWSD + lake zoning scripts (Figs. 1–4)
    ├── 02_golmud_weibull/
    │   └── README.md                         # Placeholder for Golmud 71-site Weibull RDEM loss calculation (Eq. 10)
    ├── 03_golmud_network/
    │   ├── step1_corridor_1d_interpolation.py        # 1D along-route linear interpolation across 51 anchor sites (Eq. 8)
    │   └── step2_connected_network_2d_idw_zoning.py  # 2D IDW completion & 4-SSP time-to-threshold network zoning (Eq. 9)
    └── 04_figures_qgis/
        ├── qgis_layout_helpers_corridor.py           # Editable QGIS layout helpers for corridor-level maps
        ├── qgis_layout_helpers_network.py            # Editable QGIS layout helpers for connected network maps
        ├── fig_ed6_golmud_sampling_and_interpolation.py  # Extended Data Fig. 6 (sampling sites & 1D/2D schemes)
        ├── fig_ed7_golmud_site_rdem_loss_4ssp.py         # Extended Data Fig. 7 (2075 RDEM loss across 71 sites)
        ├── fig5_golmud_network_zonation_4ssp.py          # Main Fig. 5 (306.22 km network time-to-40%-loss zoning)
        └── fig6_golmud_scenario_consistency.py           # Main Fig. 6 (inter-scenario consistency map)
```

---

## Script-to-manuscript mapping

| Module / Script | Manuscript Correspondence | Status |
| :--- | :--- | :--- |
| `src/01_plateau_zoning/` | Equations (1)–(7); Figs. 1–4; Extended Data Figs. 1–5; Extended Data Table 1 | To be added by authors before public release |
| `src/02_golmud_weibull/` | Equation (10); 71-site Weibull bilinear interpolation | To be added by authors before public release |
| `src/03_golmud_network/step1_corridor_1d_interpolation.py` | Equation (8); 1D along-route linear interpolation (197.04 km) | Included |
| `src/03_golmud_network/step2_connected_network_2d_idw_zoning.py` | Equation (9); 2D IDW completion (109.18 km), 306.22 km network tiers & 4-SSP consistency | Included |
| `src/04_figures_qgis/fig_ed6_golmud_sampling_and_interpolation.py` | Extended Data Fig. 6 (built-up area, river/lake & interpolation map) | Included |
| `src/04_figures_qgis/fig_ed7_golmud_site_rdem_loss_4ssp.py` | Extended Data Fig. 7 (site-level 2075 RDEM loss under four SSPs) | Included |
| `src/04_figures_qgis/fig5_golmud_network_zonation_4ssp.py` | **Fig. 5** (four-scenario connected road network durability zoning) | Included |
| `src/04_figures_qgis/fig6_golmud_scenario_consistency.py` | **Fig. 6** (scenario-invariant vs. climate-sensitive road segments) | Included |
| `src/04_figures_qgis/qgis_layout_helpers_*.py` | Shared PyQGIS vector styling and print-layout helper modules | Included |

---

## Input datasets

Raw third-party datasets are not redistributed in this repository; please obtain them from their official archives and place them under `data/` (see `data/README.md`):

1. **Downscaled CMIP6 daily forcing (0.1°, 1979–2013 & 2015–2100)** — National Tibetan Plateau/Third Pole Environment Data Center (TPDC).
2. **Harmonized World Soil Database (HWSD v1.2)** — FAO / IIASA.
3. **TP_LAKE_2020 inventory & 131-lake hydrochemical salinity dataset** — National Tibetan Plateau/Third Pole Environment Data Center (TPDC).
4. **Golmud 0–10 cm surface soil salinity dataset (2020–2022)** — National Cryosphere Desert Data Center (`https://doi.org/10.12072/ncdc.minqin-salin-stn.db7063.2026`).
5. **Qinghai road network, waterway and land-use vector data** — OpenStreetMap via Geofabrik (`https://download.geofabrik.de/asia/china/qinghai.html`).

---

## Environment & reproduction

- **Python**: `>= 3.10`
- **Core packages**: install via `pip install -r requirements.txt` (requires GDAL/OGR).
- **GIS / Cartography**: QGIS `>= 3.44 LTR` (`qgis.core`, `qgis.PyQt`) is required for `src/04_figures_qgis/`.

Optional environment variables can override default relative paths:

```bash
export GOLMUD_QGIS_DIR=/path/to/golmud_qgis_gpkg_dir
export OSM_SHP_DIR=/path/to/qinghai-osm-shp
export QGIS_PREFIX_PATH=/path/to/qgis-ltr
export QT_QPA_FONTDIR=/path/to/fonts
```

Run corridor-scale and connected-network zoning:

```bash
python src/03_golmud_network/step1_corridor_1d_interpolation.py
python src/03_golmud_network/step2_connected_network_2d_idw_zoning.py
```

Run publication figure generation with QGIS Python (`python-qgis-ltr`):

```bash
python-qgis-ltr src/04_figures_qgis/fig_ed6_golmud_sampling_and_interpolation.py
python-qgis-ltr src/04_figures_qgis/fig_ed7_golmud_site_rdem_loss_4ssp.py
python-qgis-ltr src/04_figures_qgis/fig5_golmud_network_zonation_4ssp.py
python-qgis-ltr src/04_figures_qgis/fig6_golmud_scenario_consistency.py
```

---

## License & Citation

This codebase is released under the [MIT License](LICENSE). If you use this code, please cite the accompanying article and archived software release (DOI: *to be added after Zenodo release*).
