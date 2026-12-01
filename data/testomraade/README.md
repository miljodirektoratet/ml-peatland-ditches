# Test area Trysil-Elverum

A small clip (1 × 1 km, Trysil and Elverum municipalities in Innlandet) of all
the input datasets, to check that the whole chain runs. The area has ditches in
both mire and forest, including forest on organic soil, streams, spoil mounds,
ditches with and without trees along them, mire polygons in all four density
classes, three laser projects from 2016 and 2018, and the municipal border
between Trysil and Elverum. The run gives 268 ditch lines (14 km), 74 stream
lines, 55 polygons and the two municipalities.

Run it with `config/testomraade.yaml`, see README.md. The whole chain, with the
prediction on CPU, takes less than a minute.

## How the clip was made

Each dataset is clipped from the same file that the national run used (file
names and dates as in `config/config.yaml` and
[docs/data_sources.md](../../docs/data_sources.md)). The values are unchanged.
`omraade.json` holds the coordinates of the three clips (EPSG:25833):

- `aoi`: the test area itself, 336 500–337 500 E, 6 774 250–6 775 250 N. It
  lies inside one tile of the national run.
- `raster_box`: the test area plus about 120 m, snapped to the grid of the
  national prediction, so that the 50 m cells for the laser year and the 2 m
  blocks for the spoil mounds fall in the same places as in the national run.
- `vector_box`: the test area plus 500 m.

The datasets:

- **The test area** (`aoi/testomraade.gpkg`) is one rectangle (`aoi`). It
  replaces the outline of Norway, and the lines are also clipped to it.
- **Prediction inputs** (`prediksjon_inndata/`), both for `raster_box`
  (336 380.5–337 630.5 E, 6 774 138–6 775 388 N):
  - `dtm_norway_50cm_gapfilled_may_nov.tif`: the 50 cm terrain model that the
    prediction used (the VRT `dtm_norway_50cm_gapfilled_may_nov.vrt`: the model
    of 2026-05-29, gaps filled from the model of 2026-11-02 and then from the
    1 m model), clipped to `raster_box` with `gdal_translate -projwin`:
    2500 × 2500 pixels at 0.5 m, float32, nodata −100, ZSTD-compressed, values
    unchanged. Here it is the same as what the run of 2026-10-16 used.
  - `norway_ortho_1m_25833.tif`: an empty placeholder for the orthophoto, which
    is not open data. Same grid as the original (the pixels are
    1.0000000000114 m and lie where the original's pixels lie), 3 bands, uint8,
    nodata 0, but all values are 0. It covers `raster_box` (1251 × 1251 pixels).
- **The prediction** (`prediksjon/`): `20261123_rgb-dtm50_grofter_pred_raw.tif`
  (3 bands) and `20261123_rgb-dtm50_grofter_pred_normalized_mi.tif`, clipped
  from the national rasters to exactly `raster_box` with
  `gdal_translate -srcwin 414000 1165000 1250 1250` (1250 × 1250 pixels at
  1 m), ZSTD-compressed, values unchanged.
- **Elevation data** (`hoydedata/`): the 50 cm terrain model of 2026-11-02
  clipped to `raster_box`, and the 1 m terrain model and the canopy height model
  (CHM, with its flag file) clipped to `raster_box` plus 2 m. The pixels are the
  same as in the original (`gdal_translate -srcwin`, ZSTD-compressed). Like the
  original, the CHM file has no coordinate system in its header.
- **Grunnkart for arealanalyse** (`grunnkart/`): all polygons of the layer
  `grunnkartflate` that touch `raster_box` plus 50 m, whole (not clipped),
  stored as GeoPackage instead of FileGDB, with the same layer and fields.
- **Municipalities and counties** (`administrative/`): the municipalities (layer
  `kommune`) and the county (layer `fylke`) that touch `vector_box`, whole and
  with all fields. Only the layers the chain reads are included.
- **Laser data** (`laserdata/`): the rows of the tile table and the polygons of
  the five coverage files and NHM_ProsjektDekning that touch `vector_box`, whole
  and with all fields. The area lies in one tile from the first run of the
  50 cm model; the two files for the second run are included anyway (four
  polygons each), so that all files and layers exist.
- **Lines taken out** (`lines_to_remove.csv`): the same file as for the whole
  country. The line is not in the test area, so it has no effect here.

### The prediction in the test area

`grofter predict -c config/testomraade.yaml` runs the prediction for
`raster_box` on CPU, with 1024 m windows (`window: 2048`) instead of 2048 m, so
there are four windows and it takes about 15–20 seconds with 4 threads. The
rasters it writes have the same grid as the rasters in `prediksjon/`, because the
terrain model in `prediksjon_inndata/` lies on that grid, but different values:
without the orthophoto the models only see the terrain, and the terrain model
only covers `raster_box`, while the windows reach further out. So it only shows
that the step runs; the lines are made from the rasters in `prediksjon/`.

With the real orthophoto, `grofter predict` puts the ditches in the same places
as the delivery, with nearly the same values, but not exactly the same: the
windows are laid out from the terrain model, not as in the national run of 2026
(see docs/method.md, the section on the prediction).

## Comparison with the delivery

The run of the test area has been compared with the delivered files
(2026-12-01) within the test area:

- All 246 ditch lines and 71 stream lines that lie entirely inside the area have
  exactly the same geometry as the delivered lines, and the same probability,
  uncertainty, length, land cover code and laser fields. Lines that cross the
  edge are cut there.
- The width differs for about one line in ten, typically by 2 cm and at most
  12 cm, and the depth and the mounds for a few lines by 1–7 cm. The volume,
  which is computed from depth and width before rounding, differs for about one
  ditch line in five, by at most 1.6 m³. The reason is that small gaps in the
  50 cm model are filled from the 1 m model over the whole tile, and the result
  depends slightly on the size of the tile. With the gaps filled the way the
  national tile filled them, all these values are equal.
- Canopy cover and tree height differ slightly for about one ditch line in ten,
  because they depend on the neighbouring lines and the order of the lines in
  the file. With the delivered lines in the same order, all values are equal.
- The polygons that lie entirely inside the area have the same geometry and the
  same values, except for the means that build on the fields above. The
  municipal figures only cover the test area.
- Bands 1–5 of the raster equal the national data for the same area.

The data belong to their respective providers and follow their licences.
