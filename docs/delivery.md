# The delivery

The delivery of 2026-12-01 to Miljødirektoratet is three GeoPackage files and one
raster, all in EPSG:25833 (ETRS89 / UTM zone 33N). "2006-2025" in the file names
is the period in which the laser data were collected. All fields are explained
in [attributes.md](attributes.md).

`grofter delivery` and `grofter raster` write the files to
`<out_dir>/leveranse/`, in the same two folders as in the delivery:

## grofter_norge_gpkg

| File | Layer | Content | Rows | Size |
| --- | --- | --- | ---: | ---: |
| `grofter_linjer_norge_2006-2025_25833.gpkg` | `grofter` | ditch lines, 127 169 km, with attributes. The main product | 3 115 509 | 9.0 GB (whole file) |
| | `bekker` | stream lines, 692 186 km, without the fields for volume, mounds and vegetation | 22 183 855 | |
| `grofter_flater_norge_2006-2025_25833.gpkg` | `flater` | the forest and mire polygons of the land cover map that have ditch lines, with land cover and ground conditions from the map and sums for the ditches | 860 078 | 3.9 GB |
| `grofter_kommuner_norge_2006-2025_25833.gpkg` | `kommuner` | sums for each municipality, for mire and forest separately | 357 | 17 MB |
| `styling/` | | the QGIS map style, one QML file per layer (`grofter.qml`, `bekker.qml`, `flater.qml`, `kommuner.qml`) | 4 files | |
| `SHA256SUMS.txt` | | checksums for the three files | | |

The lines have geometry type LineString, the polygons and municipalities
MultiPolygon. The fids in the line file are the same as in the lines step, so
ditches and streams do not have overlapping fids.

## grofter_norge_geotiff

| File | Content | Size |
| --- | --- | ---: |
| `grofter_sannsynlighet_norge_2006-2025_25833.tif` | the prediction raster for the whole country, 1 m pixels (1 191 261 × 1 492 462), 5 bands, Cloud Optimized GeoTIFF with overviews in 12 levels | about 113 GB |
| `grofter_sannsynlighet_norge_2006-2025_25833.qml` | QGIS map style: ditches red and streams blue | |
| `grofter_sannsynlighet_norge_2006-2025_25833_laseraar.qml` | QGIS map style that shows the laser year (band 4) | |
| `SHA256SUMS.txt` | checksums for the three files | |

| Band | Content |
| ---: | --- |
| 1 | probability of background, 0–100 |
| 2 | probability of ditch, 0–100 |
| 3 | probability of stream, 0–100 |
| 4 | laser year minus 2000 for the laser data behind the terrain model, in 50 m cells (18 means 2018, 0 means no laser data) |
| 5 | alpha band for display: ditches are fully opaque from 25 % probability, streams at most 25 % opaque |

All bands are integers (Byte), and 255 means no data. GeoTIFF has one nodata
value for the whole file, so 255 is set as nodata on all five bands, but bands
4 and 5 never have the value 255. The raster covers the whole country, also
outside forest and mire, while the lines are only extracted in forest and mire.

## Checks

`sha256sum -c SHA256SUMS.txt` in each of the two folders should give OK for all
files. The `raster` step also checks the raster after writing it: valid Cloud
Optimized GeoTIFF, band descriptions and overviews, 40 random windows at full
resolution against the prediction, the years and the alpha formula, and the
alpha band and years on every overview level. The log ends with "ALL OK".

## Good to know

- **Forest and mire only.** The lines are extracted where the land cover map has
  forest (land cover code 31–35) or mire (60–65), at least 10 m from built-up
  areas, transport and agriculture. `arealdekkekode` is the code or codes the
  line crosses, for example `60 / 62`.
- **The map shows the ditches as they were when the laser data were collected.**
  A ditch that has been blocked since then appears as an ordinary ditch. 12 ditch
  lines lie outside all laser projects and have empty laser fields.
- **The polygon file and the municipality file.** The polygon file only has the
  polygons with ditch lines. The municipality file sums all forest and mire
  polygons in the municipality, also those without ditch lines.
- **Lines at polygon borders.** A line along the edge of a polygon can lie up to
  1 m outside it. The ditch length in the polygon file is therefore about 220 km
  lower than in the line file.
- **Rounding.** The numbers in the line file are rounded to two decimals, and the
  numbers in the polygon and municipality files to three decimals.
