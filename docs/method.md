# Method

A short description of how the ditch map is made, step by step. The method is
described in more detail in the final report. The numbers and rules are in the
code, next to the step that uses them; the run settings are in
`config/config.yaml`.

## 1. The steps

| Step | Command | Code | Result |
| --- | --- | --- | --- |
| Prediction | `grofter predict` | `src/grofter/predict/` | probability of ditch, stream and background and the uncertainty, for every 1 m pixel |
| Lines | `grofter lines` | `src/grofter/lines/`, `vegetation.py`, `laser.py` | ditch and stream lines with attributes |
| Polygons and municipalities | `grofter aggregate` | `src/grofter/aggregate.py` | sums per forest and mire polygon, per municipality and per county |
| Delivery files | `grofter delivery` | `src/grofter/delivery.py` | the three GeoPackage files with Norwegian field names and map styles |
| Raster | `grofter raster` | `src/grofter/raster/` | the prediction raster with laser year and alpha band, and its map style |

`grofter run` runs all the steps in this order. Which files each step reads and
writes is described in [data_flow.md](data_flow.md).

## 2. Prediction

For every 1 m pixel, the prediction gives the probability of background, ditch
and stream, and the uncertainty. It is made with three models that were trained
on ditches and streams from FKB-Vann (see [models/README.md](../models/README.md)).
The code in `src/grofter/predict/` uses the same models and the same computation
as the program that made the prediction in 2026 (`geoml-predict` in GEOML, Field
Geospatial's machine learning framework), but lays out the windows from the
terrain model it is given (see "Windows"). Training is not included.

**Inputs.** The orthophoto (Norge i bilder, RGB, 1 m) and the 50 cm terrain model
(May 2026, gaps filled from the November model and then from the 1 m model, see
[data_sources.md](data_sources.md)). Both are read on the grid of the terrain
model (0.5 m); each pixel gets the value of the orthophoto pixel under its
centre. The orthophoto is divided by 255, so the values go from 0 to 1. A
smoothed version of the terrain model (Gaussian smoothing with a standard
deviation of 20 m) is subtracted from it, and the difference is multiplied by
0.25, so ±4 m becomes ±1. This leaves only the local forms, such as ditches,
mounds and stream valleys, while the elevation above sea level and the large
slopes disappear. Pixels without terrain data are left out when the smoothed
version is computed, and get relief 0, as the models were trained; a gap in the
terrain model then does not become a steep edge in the relief around it.

**The models.** Each model reads the 50 cm terrain model through two convolution
layers that give 16 channels at 1 m. The orthophoto is merged to 1 m (the mean of
2 × 2 pixels). The 19 channels go into a U-Net with an EfficientNet-B0 encoder,
which gives three values per 1 m pixel, one for each class. The models are
identical, only trained with different seeds.

**Windows.** The area is divided into windows of 2048 × 2048 m (4096 × 4096
pixels at 0.5 m), laid out from the north-west corner of the terrain model: every
window starts on a pixel corner of the terrain model, and every 1 m pixel of the
result is exactly 2 × 2 pixels of the terrain model. The result therefore lies in
the same place as the terrain model, wherever its grid starts. The windows are
spaced 1928 m apart, so neighbouring windows overlap by 120 m, and the first ones
start 60 m outside the area. Each window gives a result for the whole window. In
the outermost 60 m along the edge, as far as the smoothing in the relief reaches
(3 × 20 m), the result gets a weight that rises from 0 to 1 (a cosine curve), and
where windows overlap, the value is the weighted mean of the windows. This leaves
no visible seams, and the values at the edge of a window, where the model sees
the least of the surroundings, count the least.

**The mean of the models and the uncertainty.** For each window, each model's
values are converted to probabilities for the three classes (softmax). The
delivered probability is the mean of the three models. The uncertainty is the
part of the total doubt that comes from the models disagreeing (normalised mutual
information): the entropy of the mean minus the mean of each model's entropy,
divided by the entropy of the mean. It is 0 when the models say the same thing,
even if they are equally uncertain, and 100 when all the doubt comes from their
disagreement. With `predict.entropy: true`, the entropy of the mean, divided by
log2(3), is also written as a separate raster.

**The result.** Two 1 m rasters in EPSG:25833, on the grid of 2 × 2 pixels of the
terrain model, covering the bounding rectangle of the area within the terrain
model:

| File | Content |
| --- | --- |
| `grofter_pred_raw.tif` | bands 1–3: probability of background, ditch and stream, 0–100 |
| `grofter_pred_normalized_mi.tif` | the uncertainty, 0–100 |

The values are integers, rounded; 255 means no data.

**Running.** `grofter predict -c config/config.yaml` runs the area in
`predict.aoi` (the outline of Norway), or another area with `--aoi file.gpkg` or
`--aoi minx,miny,maxx,maxy`. `predict.device: auto` uses a GPU when the machine
has one, otherwise the CPU.

**The same values as in 2026?** The models are the same, but in 2026 the windows
lay on a fixed grid for the whole country and overlapped by 64 m, gaps in the
terrain model were smoothed as 0 m, and the values were truncated. A new run
therefore gives nearly, but not exactly, the delivered values, with the ditches
in the same places. With the 2026 terrain model
(`config/dtm_norway_50cm_gapfilled_may_nov.vrt`), the 1 m pixels are shifted half
a metre east–west relative to the delivered rasters, because the delivered
rasters followed the grid of the windows in 2026.

## 3. Ditch lines

The lines are extracted from the prediction and the terrain models. The country
is divided into tiles (square clips processed one by one) of 4096 × 4096 m, and
each tile is read with a 32 m overlap with its neighbours.

**Where there can be ditches.** A pixel can become part of a line when the sum of
the ditch and stream probabilities is over 15 %, and the pixel lies in forest
(land cover code 31–35) or mire (60–65) in Nasjonalt grunnkart for arealanalyse,
at least 10 m from built-up areas, transport and agriculture (codes 11, 12, 21
and 22).

**The centre lines.** From the 1 m terrain model, a terrain index is computed
that shows how much lower each pixel lies than its surroundings (the difference
from the terrain smoothed over 1 to 4 m, on average). The index is multiplied by
the sum of the ditch and stream probabilities, smoothed slightly and
thresholded. What remains is thinned to lines one pixel wide. These follow the
bottom of the depression where the models see a ditch or stream. The last three
pixels of each free end are removed, because the thinning makes small hooks
there.

**The line network is cleaned.** Line pieces with ends closer than 0.5 m are
joined. Loops (small rings in the line network) with a perimeter under 20 m
become a single junction, and short side branches under 10 m are removed. The
lines then run from junction to junction. Each attribute is the mean along the
line, weighted by length. Finally the lines are smoothed (simplified with 1 m
tolerance, two rounds of corner cutting with the end points locked, simplified
with 0.25 m) and the coordinates are rounded to 1 cm.

**Ditch or stream.** A line is a ditch when the mean ditch probability along the
line is at least as high as the mean stream probability. Otherwise it is a
stream.

**Probability and uncertainty.** `groft_sanns` and `bekk_sanns` are the mean
probability from the three models along the line, from 0 to 1. `usikkerhet` is
the mean uncertainty along the line, in percent: how much of the doubt comes
from the models disagreeing. A probability of 0.5 can be a shallow ditch where
all the models agree, or a case the models have not seen before, where one says
0 and another 1. The two numbers should therefore be read together.

**Depth and width.** They are measured on the 50 cm terrain model. Small gaps in
it are filled from the 1 m model. A morphological closing with a 6 m window fills
each ditch up to its lowest edge, and the difference from the terrain is the
ditch depth in each pixel. It gives the same depth in flat and sloping terrain.

- `dybde` (depth): the largest depth within 4 m of the centre line (the centre
  line does not always lie exactly at the bottom).
- `bredde` (width): twice the distance from the ditch bottom out to the edge. The
  edge is where the depth is less than 0.3 m, or less than half the ditch depth
  where the ditch is shallower than 0.6 m, but at least 0.05 m. The widest value
  within 1.5 m of the centre line is used.
- The rasters are transferred to 1 m by taking the largest value in each 1 m
  pixel, so that the fine details are not lost.
- `volum` (volume) = 0.6 × depth × width × length, and `groft_vol_m` is the
  volume per metre of ditch. The factor 0.6 is fitted to cross-sections of
  ditches measured in the field by Sállir Natur.

**Spoil mounds.** The material from the digging often lies as mounds along the
ditch. They are measured on the same 50 cm model, mirroring the depth. First a
smoothed terrain (Gaussian filter, 10 m) is subtracted, so that a slope is not
read as a mound. A morphological opening with a 6 m window then removes what
sticks up and is narrower than 6 m, and the difference from the terrain is the
mound height in each pixel. So that hummocks and uneven mire do not count, the
local median over 18 m is subtracted. `voll_hoyde` is the highest value within
4 m of the centre line. `voll_volum` is the mean height in a 10 × 10 m window
multiplied by 10 m, a rough measure of the volume in m³ per metre of ditch. The
mounds have not been checked in the field.

**Vegetation along the ditches** (ditches only). From the canopy height model
(CHM, 1 m), the zone from the ditch edge (half the width from the centre line)
and 5 m out is used. Each pixel in the zone belongs to the nearest ditch line.
Pixels without data, where the surface model or the terrain model lacks data,
and with heights over 50 m (errors in the model) are left out.

- `kronedekning` (canopy cover): the share of the pixels in the zone with
  vegetation at least 2 m tall, from 0 to 1.
- `veg_hoyde_m`: the median height of these pixels. It is empty when there are
  fewer than ten such pixels.

**Laser data.** For each line, the laser project behind the 50 cm model where the
line runs, with year and point density (`laser_prj`, `laser_aar`, `laser_pkt`).
Each tile of the 50 cm model was made from the coverage of the laser projects in
one particular run, and after prioritisation the projects do not overlap. A line
that runs through several projects gets the project where most of its length is.
Where a gap in the 50 cm model was filled from the 1 m model, the project is
still that of the 50 cm tile.

**Lines taken out.** `config/lines_to_remove.csv` has one ditch line with a wrong
depth (an error in the terrain model there). It is found by location and type,
since the fids change between runs, and is removed from the delivery.

**Rounding.** All numbers on the lines are rounded to two decimals. The delivery
is checked for this when the file is written.

## 4. Polygons, municipalities and counties

**The polygons** are the forest and mire polygons (land cover codes 31–35 and
60–65) of the land cover map, clipped at the national border. Only the ditch
lines are used, not the streams. A line that runs through several polygons is
split at the polygon border.

- `groft_lengden`: the ditch length in the polygon, and `tetthet_m_ha` the length
  per hectare. Polygons under 0.1 ha have no density, because narrow leftover
  polygons along a ditch would otherwise get thousands of metres per hectare.
- `volum`: the ditch volume in the polygon. Each line contributes volume in
  proportion to how much of its length lies in the polygon.
- `dybde`, `bredde`, `sannsynlighet`, `usikkerhet`, `kronedekning` and
  `veg_hoyde_m`: means over the lines in the polygon, weighted by length. Lines
  without a value are not counted.
- Sure ditch lines are lines with `groft_sanns` of at least 0.5. In the
  validation, about half of the length below 0.5 was not ditch.
- `naer_groft_andel`: the share of the polygon that lies within 25 m of a sure
  ditch line, also a line in a neighbouring polygon. 25 m is about how far out the
  water table rose when ditches were blocked on raised bogs.
- `tetthetsklasse` (density class): for mire polygons of at least 0.1 ha, from
  the density of sure ditch lines: "ingen påviste grøfter" (no detected ditches:
  no sure ditch lines), "lav grøftetetthet" (low ditch density: under 100 m/ha),
  "middels grøftetetthet" (medium ditch density: 100 to under 400 m/ha) and "høy
  grøftetetthet" (high ditch density: 400 m/ha or more). The classes only describe
  the ditch density in the map and are not calibrated against the effect on the
  vegetation. The limit of 400 m/ha corresponds to a ditch network for effective
  drainage of mire (see the final report), and the limit of 100 m/ha is set by
  judgement.
- `ruhet` (roughness): the standard deviation of the 1 m terrain model after a
  smoothed terrain (Gaussian filter, 20 m) is subtracted, a measure of how uneven
  the surface is. Heights below −50 m and above 2600 m are treated as errors in
  the terrain model.
- The numbers are rounded to three decimals.

The delivery only has the polygons with ditch lines. They get back
`arealdekkeniva1` and `grunnforhold` from the land cover map, and the join is
checked against land cover code, municipality number and ground conditions.

**The municipalities** sum all forest and mire polygons in the municipality, also
those without ditch lines, for mire (`_myr`) and forest (`_skog`) separately:
area, ditch length, density, length of sure lines, area and share near a ditch,
the length-weighted means and the volume. For mire, the area is split by density
class, and for forest, the area and ditch length on organic soil (`grunnforhold`
= organiskeJordlag, organic layer thicker than 30 cm, likely former mire) are
given separately. The sums per county and for the whole country are written to a
CSV file alongside, for the tables in the report. It is not delivered.

## 5. The raster

The raster is the prediction for the whole country in 1 m pixels, in five bands:

| Band | Content |
| --- | --- |
| 1–3 | probability of background, ditch and stream, 0–100 (255 = no data), unchanged from the prediction |
| 4 | laser year minus 2000 for the laser data behind the 50 cm model, in 50 m cells (0 = no laser data) |
| 5 | alpha band for display |

Band 4 comes from a separate 50 m raster, made from the same tiles and laser
projects as the laser fields on the lines. Each 1 m pixel gets the year of the
cell that contains the centre of the pixel.

The alpha band makes the ditches fully opaque from 25 % probability and the
streams at most 25 % opaque:

```text
alpha = min(254, round(interp(ditch, [0, 5, 25, 100], [0, 0, 255, 255]))
               + round(interp(stream, [0, 5, 25, 100], [0, 0, 64, 64])))
```

and 0 where there is no prediction. Alpha is at most 254, so no band has 255
except no data in bands 1–3. The file has overviews in 12 levels: bands 1–3 are
the mean of the pixels, band 4 is taken from the 50 m raster without averaging,
and band 5 is computed with the formula from bands 2 and 3 on the same level.
The raster is a Cloud Optimized GeoTIFF with ZSTD compression and 512-pixel
blocks.

## 6. Map styles

The map style is stored inside each GeoPackage file (the table `layer_styles`,
which QGIS uses automatically) and as separate QML files.

- `grofter`: shades of red by `usikkerhet`, the classes under 1, 1–1.5, 1.5–2.5,
  2.5–6 and 6 % or more.
- `bekker`: blue (#0000ff) at 25 % opacity, like the streams in the raster.
- `flater`: mire in shades of red and forest in shades of green by
  `tetthet_m_ha`, the classes under 25, 25–100, 100–200, 200–400 and 400 m/ha or
  more. Polygons without a density (under 0.1 ha) are shown in the lowest class.
- `kommuner`: shades of red by `tetthet_m_ha_myr`, the same classes.
- The raster: ditch red (band 2, 0–50), stream blue (band 3, 0–100) and band 5 as
  alpha. `…_laseraar.qml` shows band 4 in classes of laser year.

## 7. A new run

The code and settings are the ones that made the delivery of 2026-12-01. With the
same inputs, a new run for the whole country gives the same lines and values,
with these exceptions:

- **The prediction was made in two passes.** On 2026-10-16 for the whole country
  on the 50 cm model of May 2026, and on 2026-11-23 only where the May model had
  gaps, laid on top. `grofter predict` runs the whole country in one pass on the
  terrain model with the gaps filled (see [data_sources.md](data_sources.md)), so
  every pixel gets the same terrain data. The values can therefore differ
  slightly where the May model had gaps.
- **The vegetation depends on the order of the lines.** Where two lines are
  equally close to a pixel in the zone, or run through the same pixel, the order
  in the file decides which line gets the pixel.
- **A run of a smaller area** gives the same lines inside the area, but lines
  that cross the edge are cut there. Depth, width and mounds can differ in the
  second decimal where the 50 cm model has small gaps, because the gaps are filled
  from the 1 m model over the whole tile, and the result depends slightly on the
  size of the tile. The polygons at the edge are clipped, and the municipal
  figures only cover the area.
- **Prediction on CPU or GPU.** The two give slightly different numbers: 88–99.9 %
  of the pixels are identical, and nearly all the others are within ±1. A run on
  CPU therefore does not give exactly the delivered rasters, which were made on
  GPU (see section 2).
- **The overviews in the raster** depend on the size of the whole raster (a clip
  gives slightly different means in the overviews), while all pixels at full
  resolution are the same.

## 8. Run time

The runs in 2026 were done on a Linux server shared with other jobs, at low
priority.

| Step | Time | Settings |
| --- | --- | --- |
| Prediction, whole country | 33 hours for about 95,000 windows, then 11 hours to merge the windows and write the rasters | one GPU (NVIDIA RTX PRO 6000, 96 GB), eight windows at a time. On CPU with 8 threads one window takes about 13 seconds, so the whole country would take about two weeks |
| Lines, whole country | about 5 hours, plus about 1 hour for the laser fields | 48 processes, under 380 GB memory |
| Polygons and municipalities | about 75 minutes | 20 processes, under 220 GB memory |
| Delivery files | a few minutes | 8 processes |
| Raster | about 3 hours for the overviews, 13 minutes for the alpha band, 7 hours for the COG file | 4 threads, 24 processes for the alpha band; about 180 GB free space |

The test area (`config/testomraade.yaml`) runs in less than a minute, also on an
ordinary PC without a GPU.
