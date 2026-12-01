# Data sources

All input datasets the ditch map is computed from. The paths are in
`config/config.yaml` (the key in parentheses). The last two tables only apply to
the scripts in `scripts/`, which rebuild two of the laser data tables. All data
are in EPSG:25833. `grofter config check` checks that all sources exist.

## The prediction

| Dataset | Provider | Version | Format | Used for |
| --- | --- | --- | --- | --- |
| The three models (`predict.models`) | Field Geospatial | trained 2026-10-15 | PyTorch, weights only (`models/`) | the prediction |
| Orthophoto (`predict.ortho`) | Norge i bilder | 1 m RGB mosaic | GeoTIFF | the prediction. Not open data |
| Terrain model 50 cm, gaps filled (`predict.dtm50`) | Field Geospatial, from the laser data of Nasjonal detaljert høydemodell | the 50 cm model of 2026-05-29, gaps filled from the model of 2026-11-02 and then from the 1 m model | VRT over three GeoTIFF files | the prediction |
| Outline of Norway (`predict.aoi`, `paths.aoi`) | Field Geospatial | 2025, 448 polygons | GeoPackage | the area that is predicted, and the clipping of the polygons |

## Lines, polygons and raster

| Dataset | Provider | Version | Format | Used for |
| --- | --- | --- | --- | --- |
| The prediction rasters (`pred_raw`, `pred_mi`) | Field Geospatial | 2026-11-23 (`20261123_rgb-dtm50_grofter_pred_raw.tif`, `…_normalized_mi.tif`), made in two passes (see method.md, section 7); `grofter predict` makes them again | Cloud Optimized GeoTIFF, 1 m | the lines and bands 1–3 of the raster |
| Terrain model 1 m (`dtm_1m`) | Kartverket, Nasjonal detaljert høydemodell | mosaic from 2023, gaps filled (`Norway_DTM_1m_2023_UTM33_filled.tif`) | GeoTIFF | the terrain index for the lines, filling gaps in the 50 cm model, roughness |
| Terrain model 50 cm (`dtm_50cm`) | Field Geospatial, from the point clouds of Nasjonal detaljert høydemodell (laser data 2006–2025) | 2026-11-02 (`20261102_dtm_norway_50cm_cog.tif`, nodata −9999.9) | Cloud Optimized GeoTIFF | depth, width, spoil mounds |
| Canopy height, CHM 1 m (`chm`, `chm_flags`) | Kartverket, national canopy height model | extract of 2026-09-11, with the flag file `_flags.tif` | GeoTIFF | canopy cover and tree height along the ditches |
| Nasjonalt grunnkart for arealanalyse (`grunnkart`) | NIBIO, Geonorge | annual version 2025, layer `grunnkartflate` | FileGDB, national | where lines are extracted (forest and mire), land cover code, the polygons, land cover and ground conditions |
| Municipalities (`kommuner`) | Kartverket, Administrative enheter (Geonorge) | 2026-02-27, layer `kommune` | GeoPackage | the municipality file |
| Counties (`fylker`) | Kartverket, Administrative enheter (Geonorge) | 2026-02-27, layer `fylke` | GeoPackage | county names and the sums per county |
| The tiles of the 50 cm model (`laser.tile_sources`) | Field Geospatial | 2026-11-26, made with `scripts/build_tile_sources.py` | GeoParquet | which laser project coverage each tile was made from |
| Coverage of the laser projects, prioritised (`laser.footprints_march`, `laser.footprints_april`) | Field Geospatial, from the project coverage of Nasjonal detaljert høydemodell | 2026-03-26 and 2026-04-23 | GeoPackage | laser project, year and point density for the tiles from the first run of the 50 cm model |
| The coverage, prioritised for the second run (`laser.footprints_v2_oct`, `laser.footprints_v2_nov`) | Field Geospatial | 2026-10-09 (recreated with `scripts/reconstruct_v2_priority.py`) and 2026-11-02 | GeoParquet | the same for the tiles from the second run |
| The coverage before prioritisation (`laser.footprints_all`) | Field Geospatial, from the project coverage of Nasjonal detaljert høydemodell | 2026-04-23, 1771 deliveries | GeoPackage | coverage number (internal field, not delivered) |
| NHM_ProsjektDekning (`laser.nhm_prosjektdekning`) | Kartverket, metadata of the elevation models | 2026-09-11 | Shapefile | coverage number for projects that lack it above |
| Lines taken out (`lines_to_remove`) | Field Geospatial | 2026-11-23, one line | CSV (`config/lines_to_remove.csv`) | removed from the delivery |

## For the scripts only

`scripts/build_tile_sources.py` rebuilds the tile table from the production files
of the 50 cm model. On 2026-11-26 it gave a file that is byte for byte identical
to the one that was used.

| Dataset | Provider | Used for |
| --- | --- | --- |
| `20261102_dtm_norway_50cm.vrt` and the production logs (`tiles/*_ndh_dtm.log`, `v2/runs/*/log.txt`) | Field Geospatial | which run made each tile |
| Map sheet grid 1:10 000, UTM zone 33 (`utm_zone_33_mapsheet10000_full.gpkg`) | Kartverket | the outline of each tile |

`scripts/reconstruct_v2_priority.py` recreates the prioritisation of the coverage
of 2026-10-09, which was overwritten on 2026-11-02. It reads
`v2/work/footprints.parquet` (all 1771 deliveries) and uses the prioritisation
code of that time (`scripts/ndh_raster_priority_f6668f0.py`). The order of equal
priorities comes from numpy's sort, which depends on the machine, so the script
must run on the same type of machine to give the same file.

## Notes

**Two 50 cm terrain models.** The prediction used the 50 cm model of May 2026,
which the models were trained with, with the gaps filled from the November model
and then from the 1 m model. This combination is the VRT file
`config/dtm_norway_50cm_gapfilled_may_nov.vrt` (replace `<DATA>` in it). The
lines use the November model, which covers more, with small gaps filled from the
1 m model.

**The orthophoto is not open data.** It cannot be put in the repository, and the
test area has an empty placeholder with the same grid, bands and data type (see
`data/testomraade/README.md`).
