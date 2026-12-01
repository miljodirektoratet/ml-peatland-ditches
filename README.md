# Ditches in mires 2026 (Grøfter i myr 2026)

- **Project owner:** Miljødirektoratet (Norwegian Environment Agency)
- **Contractor:** Field Geospatial AS
- **Delivery date:** 2026-12-01
- **Download link:** <https://dataleveranser.miljodirektoratet.no/nedlasting/a9614369-bcd0-472f-8826-d5834295bd36/>

## Short description

**English.** This repository contains the code that produced the national map of
drainage ditches in mires and forests in Norway. Three neural networks (U-Net)
predict the probability of ditch, stream and background for every 1 m pixel from
a 50 cm terrain model made from airborne laser data and orthophotos. The code
turns the prediction into ditch and stream lines with length, depth, width,
volume, spoil mounds, vegetation and a measure of uncertainty, sums them per
mire and forest polygon of Nasjonalt grunnkart for arealanalyse and per
municipality, and writes the delivered GeoPackages and the prediction raster.

**Norsk.** Dette repositoriet inneholder koden som laget det landsdekkende kartet
over grøfter i myr og skog i Norge. Tre nevrale nettverk (U-Net) beregner
sannsynligheten for grøft, bekk og bakgrunn for hver piksel på 1 m fra en
terrengmodell med 50 cm oppløsning, laget fra laserdata, og ortofoto. Koden gjør
prediksjonen om til grøfte- og bekkelinjer med lengde, dybde, bredde, volum,
grøftevoller, vegetasjon og et mål for usikkerhet, summerer dem per myr- og
skogflate i Nasjonalt grunnkart for arealanalyse og per kommune, og skriver de
leverte GeoPackage-filene og prediksjonsrasteret.

## 1. Contributors

| Name | Organisation | Email |
| --- | --- | --- |
| Luis Barreiro | Field Geospatial AS | luis.barreiro@fieldgeo.no |
| Martijn Vermeer | Field Geospatial AS | martijn.vermeer@fieldgeo.no |

External partner: Sállir Natur AS (field work and validation data).

## 2. Purpose and background

Miljødirektoratet needs a national map of ditches in mires to plan mire
restoration, for monitoring, and as a knowledge base for the nature index, red-listed
habitat types and natural capital accounting. The map shows every ditch as a line
with attributes, and sums the ditches per mire and forest polygon and per
municipality.

The method in brief:

- **Prediction:** three U-Net models, trained on ditches and streams from
  FKB-Vann, compute the probability of ditch, stream and background. The mean of
  the three is the prediction, and the disagreement between them gives the
  uncertainty.
- **Lines:** where there is likely a ditch or stream, the line is placed at the
  bottom of the depression. Depth, width and spoil mounds are measured on the
  50 cm terrain model, canopy cover and tree height on the canopy height model,
  and the laser project for each line is taken from the coverage behind the
  terrain model.
- **Polygons and municipalities:** the ditches are summed per forest and mire
  polygon of the land cover map, with density, share near a ditch and density
  class, and per municipality and county.
- **Delivery:** GeoPackage files with Norwegian field names and map styles, and a
  prediction raster (Cloud Optimized GeoTIFF) with laser year and alpha band.

References:

- The final report (`rapport_grofter.pdf` in the delivery): method, validation and
  limitations.
- Jansson, U., Bakkestuen, V., Lyngstad, A. & Mienna, I.M. (2024). Utvikling av
  grøftekart i myr og torvmark i Norge med hjelp av dyplæring. NINA Rapport 2443.
- [docs/method.md](docs/method.md): how the computation is done, choices and
  limitations.

## 3. Requirements

**Hardware** (the machine the delivery was computed on):

| | |
| --- | --- |
| Operating system | Ubuntu 24.04.4 LTS (Linux kernel 6.17) |
| CPU | 2 × AMD EPYC 9355, 64 cores / 128 threads |
| RAM | 755 GB |
| GPU | 2 × NVIDIA RTX PRO 6000 Blackwell Server Edition 96 GB (driver 580.173), one used for the prediction |
| Storage | local NVMe SSD for the working files, network drive for the national input data |

The machine was shared with other jobs, and all steps ran at low priority.

**Performance and run time** for the whole country in 2026:

| Step | Time | Settings |
| --- | --- | --- |
| Prediction | 33 hours for about 95,000 windows, plus 11 hours to merge the windows and write the rasters | one GPU, 8 windows per batch |
| Lines | about 5 hours, plus about 1 hour for the laser fields | 48 processes, up to 380 GB memory |
| Polygons and municipalities | about 75 minutes | 20 processes, up to 220 GB memory |
| Delivered GeoPackage files | a few minutes | 8 processes |
| Raster | 2.9 hours overviews, 13 minutes alpha band, 7 hours COG | 4 GDAL threads, 24 processes for the alpha band, about 180 GB free disk |

The prediction can also run on CPU, but it takes about 13 seconds per window
with 8 threads, which is around two weeks for the whole country. More on this in
[docs/method.md, section 8](docs/method.md#8-run-time).

**Runtime environment.** Local machine with Linux, no container. Besides the
Python packages, the GDAL command-line tools (version 3.8 or newer, `gdal-bin`
on Ubuntu) must be on PATH: `ogr2ogr`, `gdal_translate`, `gdaladdo`,
`gdalbuildvrt` and `gdalinfo`. The delivery used GDAL 3.8.4. The steps stop with
a clear message if a tool is missing. The Python packages rasterio and pyogrio
bundle GDAL 3.12 and PROJ.

**Software.** QGIS (a recent version) to view the results.
[uv](https://docs.astral.sh/uv/) ≥ 0.12 for the Python environment.
**Programming language:** Python 3.12 (`.python-version`, `requires-python >=3.12`).

**Main packages** (locked versions in `uv.lock`): numpy 2.5.3, scipy 1.18.1,
geopandas 1.1.4, shapely 2.1.2, pyogrio 0.13.0, rasterio 1.5.1,
scikit-image 0.26.0, skan 0.13.1, pandas 3.0.5, torch 2.10.0,
segmentation-models-pytorch 0.3.4 and timm 0.9.7. The packages that affect the
computation are locked to the versions of the environment that produced the
delivery.

**Environment definition.** Defined by `pyproject.toml` and `uv.lock`; installed
exactly with `uv sync --locked`. torch in the lock file is built for CUDA 12.8 and
also runs on CPU.

**AI tools.**

- Claude Code (Anthropic) was used both for code (generation and review) and
  for documentation. The model named in the git history is Claude Opus 5.5.
- No custom instruction files (CLAUDE.md/AGENTS.md) were used.

## 4. Structure

```text
config/config.yaml        whole country: paths (placeholders <DATA>, <OUT>) and the run settings of 2026
config/testomraade.yaml   the test area (data/testomraade → outputs/testomraade)
config/dtm_norway_50cm_gapfilled_may_nov.vrt  the terrain model behind the prediction (placeholders <DATA>)
config/lines_to_remove.csv  lines taken out of the delivery
models/                   the three models (weights only), see models/README.md
src/grofter/
  cli.py                  the `grofter` command: predict, lines, aggregate, delivery, raster, run, config check
  config.py               reads the config and names the result files
  predict/                the prediction (the three models, windows, mean, uncertainty)
  lines/                  the lines: tiles.py (per tile), graph.py (line network), skeletonize.py (whole country), styled.py
  vegetation.py           canopy cover and tree height along the ditches
  laser.py                laser project, year and point density per line
  aggregate.py            polygons, municipalities and counties
  delivery.py             the delivered GeoPackage files with Norwegian field names and map styles
  raster/                 laser year (year.py), alpha band (alpha.py), COG and map style (cog.py)
  gdal_tools.py, gpkg_styles.py  helper functions
scripts/                  rebuild the laser data tables (build_tile_sources.py, reconstruct_v2_priority.py
                          + ndh_raster_priority_f6668f0.py), and export_models.py (the weights from the training files)
docs/                     documentation (see section 5)
data/testomraade/         clips of all input data (about 32 MB), see the README there
tests/                    unit tests and test_integrasjon.py (the whole chain on the test area)
```

The results are delivered separately via the download link at the top. Runs of
the test area write to `outputs/`, which is not part of the repository.

## 5. Input and output

- **Input:** 50 cm terrain model made by Field Geospatial from the laser data of
  Nasjonal detaljert høydemodell (NDH), Kartverket's 1 m terrain model and
  canopy height model, orthophotos from Norge i bilder, Nasjonalt grunnkart for
  arealanalyse 2025, Kartverket's administrative units and the coverage of the
  laser projects. The orthophotos are not open data. Full list with versions:
  [docs/data_sources.md](docs/data_sources.md).
- **Output:** ditch and stream lines (`grofter_linjer_…gpkg`, layers `grofter`
  and `bekker`), mire and forest polygons with ditch lines (`grofter_flater_…gpkg`),
  sums per municipality (`grofter_kommuner_…gpkg`) and the prediction raster
  (`grofter_sannsynlighet_…tif`), all in EPSG:25833, with QGIS map styles and
  checksums. See [docs/delivery.md](docs/delivery.md).
- **Fields:** all attributes with explanations in
  [docs/attributes.md](docs/attributes.md).
- **Data flow:** from source to delivery in
  [docs/data_flow.md](docs/data_flow.md).

## 6. Installation and running

### Check that everything runs (test area)

Without the national data, the whole chain can run on the small test area in
`data/testomraade/`, including the prediction, on CPU. The orthophotos are not
open data, so the test area has an empty placeholder (same grid, bands and data
type, only zeros), see `data/testomraade/README.md`. The lines are therefore made
from a clip of the 2026 national prediction, which is included in the test area.
It takes less than a minute:

```bash
uv sync --locked --group test
uv run --group test pytest -q tests/test_integrasjon.py
```

The test runs the whole chain on the test area and checks that every step wrote
its files, and that every delivered product exists, has rows, the right
coordinate system, valid geometry and values in the key fields. To look at the
result in QGIS, run the chain yourself (writes to `outputs/testomraade/`):

```bash
uv run grofter run -c config/testomraade.yaml
```

### The whole country

1. Install the environment:

   ```bash
   uv sync --locked
   ```

2. Replace the placeholders `<DATA>` and `<OUT>` in `config/config.yaml` and
   `<DATA>` in `config/dtm_norway_50cm_gapfilled_may_nov.vrt` with local folders.
   The run settings are the ones that were used.

3. Check that all sources can be opened (takes seconds, not hours):

   ```bash
   uv run grofter config check
   ```

4. Run the steps, one at a time or all at once:

   ```bash
   uv run grofter predict      # GPU if available (predict.device: auto)
   uv run grofter lines
   uv run grofter aggregate
   uv run grofter delivery
   uv run grofter raster
   ```

   or `uv run grofter run` (`--from STEP --to STEP` for part of the chain).
   All commands take `-c CONFIG` (default `config/config.yaml`), and `lines`,
   `aggregate` and `delivery` take `-w N` for the number of processes. A step
   whose result exists is skipped, and the lines step resumes where it stopped
   after an interruption, so the same command can be run again.

5. The laser data tables can be rebuilt if needed (both give the delivered
   files):

   ```bash
   uv run python scripts/build_tile_sources.py OUT_PREFIX --model-dir <DATA>/dtm_norway_50cm_epsg25833 \
       --mapsheets <DATA>/utm_zone_33_mapsheet10000_full.gpkg \
       --footprints-april <DATA>/20260423_ndh_footprints_g_prioritized.gpkg \
       --footprints-v2-oct <DATA>/laserdata/20261009_v2_footprints_prioritized_reconstructed.parquet
   uv run python scripts/reconstruct_v2_priority.py OUT.parquet --v2-work <DATA>/dtm_norway_50cm_epsg25833/v2/work
   ```

A new run gives the same method, but the numbers can differ slightly from the
delivered data:

- In 2026 the prediction ran on GPU. A run on CPU gives slightly different
  numbers (most pixels equal, nearly all others within ±1).
- The windows are now laid out from the terrain model, not on the fixed grid of
  2026, they overlap by 120 m instead of 64 m, gaps in the terrain model are left
  out of the smoothing (as in training), and the values are rounded instead of
  truncated. The ditches are in the same place, but the values are not exactly
  the delivered ones, and with the 2026 terrain model the 1 m pixels are shifted
  half a metre east–west relative to the delivered rasters (see docs/method.md).
- In 2026 the prediction was made in two passes with the same models: over the
  whole country on 2026-10-16 with the 50 cm model from May, and on 2026-11-23
  only where that model had gaps. One run on
  `config/dtm_norway_50cm_gapfilled_may_nov.vrt` gives every pixel the same
  terrain model.
- Canopy cover and tree height depend on the order of the lines where the zones
  along two lines overlap. A run for the whole country gives the delivered values.

The lines also need the uncertainty raster from the prediction
(`grofter_pred_normalized_mi.tif`), which is not part of the delivered raster
file.

All tests: `uv run --group test pytest -q`.

## 7. License

MIT. See [LICENSE](LICENSE).
