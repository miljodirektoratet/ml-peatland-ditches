# Data flow

From the input data to the delivery files. All results are written under
`paths.out_dir` in the config (`<OUT>`). A step skips a file that already exists,
so a run that stopped can be started again with the same command. Delete the
file to make it again.

```text
orthophoto, 50 cm terrain model (gaps filled), the three models
        │  grofter predict
        ▼
<OUT>/prediksjon/grofter_pred_raw.tif, grofter_pred_normalized_mi.tif
        │  grofter lines      + 1 m and 50 cm terrain models, land cover map, CHM, laser data, lines_to_remove.csv
        ▼
<OUT>/linjer/grofter_pred_raw_skeletonized_mounds.gpkg      (one layer, ditches and streams)
<OUT>/linjer/grofter_lines_styled.gpkg                      (layers ditch and stream)
        │  grofter aggregate  + land cover map, 1 m terrain model, municipalities, counties, outline of Norway
        ▼
<OUT>/flater/grofter_pred_mounds_aggregated.gpkg            (all forest and mire polygons + layer kommuner)
<OUT>/flater/grofter_pred_mounds_aggregated_fylker.csv
        │  grofter delivery   + land cover map
        ▼
<OUT>/leveranse/grofter_norge_gpkg/                         (lines, polygons, municipalities, styling/, SHA256SUMS.txt)
        │  grofter raster     + the prediction, laser data
        ▼
<OUT>/raster_arbeid/                                        (intermediate files)
<OUT>/leveranse/grofter_norge_geotiff/                      (the raster, two QML files, SHA256SUMS.txt)
```

## The steps

| Step | Reads (config key) | Writes |
| --- | --- | --- |
| `grofter predict` | `predict.models`, `predict.ortho`, `predict.dtm50`, `predict.aoi` | `predict.out_dir`: `grofter_pred_raw.tif` (3 bands: background, ditch, stream, 0–100, 255 = no data) and `grofter_pred_normalized_mi.tif` (the uncertainty, 0–100) |
| `grofter lines` | `paths.pred_raw`, `paths.pred_mi`, `paths.dtm_1m`, `paths.dtm_50cm`, `paths.grunnkart`, `paths.chm`, `paths.chm_flags`, `paths.laser.*`, `paths.lines_aoi`, `paths.lines_to_remove` | `linjer/grofter_pred_raw_skeletonized_mounds.gpkg`, `linjer/grofter_lines_styled.gpkg` |
| `grofter aggregate` | `linjer/grofter_lines_styled.gpkg`, `paths.aoi`, `paths.dtm_1m`, `paths.grunnkart`, `paths.kommuner`, `paths.fylker` | `flater/grofter_pred_mounds_aggregated.gpkg`, `flater/grofter_pred_mounds_aggregated_fylker.csv` |
| `grofter delivery` | `linjer/grofter_lines_styled.gpkg`, `flater/grofter_pred_mounds_aggregated.gpkg`, `paths.grunnkart` | `leveranse/grofter_norge_gpkg/` |
| `grofter raster` | `paths.pred_raw`, `paths.laser.*` | `raster_arbeid/`, `leveranse/grofter_norge_geotiff/` |

## Inside the steps

**`grofter lines`**

1. The prediction is split into tiles of 4096 × 4096 pixels. Each tile gives
   line pieces with attributes; they are stored in `<file>.spool/tiles/`, so a
   run that stops continues where it left off.
2. The line pieces are joined into networks, cleaned and merged per group of
   networks (`<file>.spool/parts/`), and written to
   `grofter_pred_raw_skeletonized_mounds.gpkg`.
3. The vegetation fields (`veg_cover_r1`, `veg_h50t_r1`) and the laser fields
   (`laser_project`, `laser_year`, `laser_density`, `laser_dekn`, `laser_n`) are
   added before the file gets its final name.
4. `grofter_lines_styled.gpkg`: the lines split into the layers `ditch` and
   `stream` (the fids are kept), the streams without the fields for mounds and
   vegetation, without the lines in `lines_to_remove.csv`, with a simple map
   style.

**`grofter aggregate`**

1. The forest and mire polygons of the land cover map are read in 20 km cells and
   clipped to the outline (`paths.aoi`).
2. The ditch lines (layer `ditch`) are overlaid on the polygons cell by cell:
   length, volume, length-weighted means, sure lines and the 25 m zone.
3. The roughness is computed from the 1 m terrain model in tiles of 4096 pixels.
4. The polygons are written with the English field names, along with the sums
   per municipality (layer `kommuner`) and per county and for the whole country
   (the CSV file).

**`grofter delivery`**

1. `grofter_linjer_norge_2006-2025_25833.gpkg`: the fields are selected, given
   Norwegian names and put in a fixed order, and it is checked that no value has
   more than two decimals.
2. `grofter_flater_norge_2006-2025_25833.gpkg`: the polygons with ditch lines,
   joined back to the land cover map for `arealdekkeniva1` and `grunnforhold`.
3. `grofter_kommuner_norge_2006-2025_25833.gpkg`: the layer `kommuner` with
   Norwegian field names.
4. The map styles are stored in the files and in `styling/`, and the checksums
   in `SHA256SUMS.txt`.

**`grofter raster`**

1. `raster_arbeid/laseraar_50m.tif`: the laser year in 50 m cells.
2. `year_b.tif`: the year minus 2000 for the extent of the raster, with
   overviews.
3. `raw3.vrt` and `raw3.vrt.ovr`: the three bands of the prediction with
   overviews (mean).
4. `alpha/`: the alpha band on each overview level.
5. `grofter_sannsynlighet_norge_2006-2025_25833.vrt`: the five bands, which are
   then written as a Cloud Optimized GeoTIFF in `leveranse/grofter_norge_geotiff/`,
   together with the two map styles.
6. The checks; the log ends with "ALL OK".

## The intermediate files

The intermediate files have English field names. For the line file, the mapping
to the delivered fields is in [attributes.md](attributes.md) (the column
"Internal name"), and for the polygon and municipality files in the lists `OURS`
and `KOM_*` in `src/grofter/delivery.py`. The line file from the lines step also
has `score_mean` and `tpi_mean` (the score and the terrain index along the line),
`mound_volume_m3` (the mound volume for the whole line), `laser_dekn` (the
coverage number) and `laser_n` (the number of laser projects the line touches).
The polygon file from the aggregation has all forest and mire polygons, also
those without ditches, and in addition `arealdekkekode`, `kommunenummer`,
`mound_height_mean`, `low_conf_share` (the share of the length with `ditch_mean`
below 0.5), `density_sure_m_ha` (the density of sure lines), `mound_v_m3` and
`mound_ditch_ratio`. None of these are delivered.
