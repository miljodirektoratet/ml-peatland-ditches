# Attributes

All fields in the delivered files, in the order they appear in the file. How the
values are computed is described in [method.md](method.md). The field names and
their order are set in one place in the code: `src/grofter/delivery.py`.

The numbers in the line file are rounded to two decimals, in the polygon and
municipality files to three decimals. An empty field (NULL) means that the value
cannot be computed, not 0.

## grofter_linjer_norge_2006-2025_25833.gpkg, layer `grofter`

One row per ditch line (LineString).

| Field | Type | Unit | Description | Internal name in the lines step |
| --- | --- | --- | --- | --- |
| `type` | text | | always `ditch` in this layer | `type` |
| `arealdekkekode` | text | | the land cover code or codes of the land cover map that the line crosses, sorted, for example `60 / 62` (31–35 forest, 60–65 mire) | `arealdekkekode` |
| `groft_sanns` | decimal | 0–1 | the ditch probability: the mean probability of ditch from the three models along the line | `ditch_mean` |
| `bekk_sanns` | decimal | 0–1 | the same for stream | `stream_mean` |
| `usikkerhet` | decimal | % (0–100) | the mean uncertainty along the line: how much of the doubt comes from the models disagreeing (normalised mutual information). Read together with `groft_sanns` | `model_disagreement_mean` |
| `dybde` | decimal | m | the mean along the line of the largest ditch depth within 4 m of the centre line | `depth_mean` |
| `bredde` | decimal | m | the mean ditch width along the line | `width_mean` |
| `lengden` | decimal | m | the length of the line | `ditch_length` |
| `volum` | decimal | m³ | 0.6 × depth × width × length | `volume_m3` |
| `groft_vol_m` | decimal | m³/m | the volume per metre of ditch, 0.6 × depth × width | `volume_density_mean` |
| `voll_hoyde` | decimal | m | the mean height of the spoil mounds along the line. Not checked in the field | `mound_height_mean` |
| `voll_volum` | decimal | m³/m | mound volume per metre of ditch. Not checked in the field | `mound_vol_density_mean` |
| `kronedekning` | decimal | 0–1 | the share of the zone from the ditch edge and 5 m out with vegetation at least 2 m tall. Empty when the zone has no usable pixels | `veg_cover_r1` |
| `veg_hoyde_m` | decimal | m | the median height of the vegetation of at least 2 m in the zone. Empty with fewer than ten such pixels | `veg_h50t_r1` |
| `laser_prj` | text | | the laser project behind the 50 cm terrain model where the line runs (where most of its length is, if it crosses several) | `laser_project` |
| `laser_aar` | integer | year | the year the laser data were collected | `laser_year` |
| `laser_pkt` | decimal | points per m² | the point density of the laser project | `laser_density` |

The three laser fields are empty for 12 ditch lines that lie outside all laser
projects.

## grofter_linjer_norge_2006-2025_25833.gpkg, layer `bekker`

One row per stream line (LineString). The fields have the same meaning as in
`grofter`. The streams do not have the fields for volume, mounds and vegetation,
and they have not been validated.

| Field | Type | Unit |
| --- | --- | --- |
| `type` | text (always `stream`) | |
| `arealdekkekode` | text | |
| `groft_sanns` | decimal | 0–1 |
| `bekk_sanns` | decimal | 0–1 |
| `usikkerhet` | decimal | % |
| `dybde` | decimal | m |
| `bredde` | decimal | m |
| `lengden` | decimal | m |
| `laser_prj` | text | |
| `laser_aar` | integer | year |
| `laser_pkt` | decimal | points per m² |

## grofter_flater_norge_2006-2025_25833.gpkg, layer `flater`

One row per forest or mire polygon of Nasjonalt grunnkart for arealanalyse with at
least one ditch line (MultiPolygon). The polygons are numbered 1..N (fid).

| Field | Type | Unit | Description |
| --- | --- | --- | --- |
| `arealdekkeniva1` | text | | `myr` (mire) or `skog` (forest), from the land cover map |
| `grunnforhold` | text | | ground conditions from the land cover map, for example `organiskeJordlag` (organic layer thicker than 30 cm) or `jorddekt` (soil-covered) |
| `areal_ha` | decimal | ha | the area of the polygon |
| `groft_lengden` | decimal | m | the ditch length in the polygon |
| `tetthet_m_ha` | decimal | m/ha | ditch length per hectare. Empty for polygons under 0.1 ha |
| `dybde` | decimal | m | the mean of `dybde` for the lines in the polygon, weighted by length |
| `bredde` | decimal | m | the same for `bredde` |
| `volum` | decimal | m³ | the ditch volume in the polygon |
| `sannsynlighet` | decimal | 0–1 | the mean of `groft_sanns`, weighted by length |
| `usikkerhet` | decimal | % | the mean of `usikkerhet`, weighted by length |
| `kronedekning` | decimal | 0–1 | the mean of `kronedekning`, weighted by length |
| `veg_hoyde_m` | decimal | m | the mean of `veg_hoyde_m`, weighted by length |
| `naer_groft_andel` | decimal | 0–1 | the share of the polygon within 25 m of a sure ditch line (`groft_sanns` at least 0.5), also one in a neighbouring polygon. 0.15 means that 15 % of the polygon lies that close to a ditch |
| `tetthetsklasse` | text | | for mire polygons of at least 0.1 ha, from the density of sure ditch lines: `ingen påviste grøfter` (no detected ditches: no sure ditch lines), `lav grøftetetthet` (low ditch density: under 100 m/ha), `middels grøftetetthet` (medium ditch density: 100 to under 400 m/ha), `høy grøftetetthet` (high ditch density: 400 m/ha or more). Empty for forest and small mire polygons |
| `ruhet` | decimal | m | the standard deviation of the 1 m terrain model after a smoothed terrain is subtracted: how uneven the surface is |

The classes only describe how dense the ditches are in the map. They are not
calibrated against the effect on the vegetation. The limit of 400 m/ha
corresponds to a ditch network for effective drainage of mire (see the final
report), and the limit of 100 m/ha is set by judgement.

A mire polygon can have the class "ingen påviste grøfter" and still be in the
file. It then only has lines with `groft_sanns` below 0.5.

## grofter_kommuner_norge_2006-2025_25833.gpkg, layer `kommuner`

One row per municipality (MultiPolygon, the municipal border from Kartverket).
The sums cover all forest and mire polygons in the municipality, also those
without ditch lines. The fields ending in `_myr` apply to the mire polygons, and
the fields ending in `_skog` to the forest polygons.

| Field | Type | Unit | Description |
| --- | --- | --- | --- |
| `kommunenummer` | text | | from Kartverket, 2026 |
| `kommunenavn` | text | | |
| `fylkesnummer` | text | | the first two digits of the municipality number |
| `fylkesnavn` | text | | |
| `areal_ha_myr` | decimal | ha | the area of the mire polygons |
| `groft_km_myr` | decimal | km | the ditch length |
| `tetthet_m_ha_myr` | decimal | m/ha | ditch length per hectare |
| `sikker_groft_km_myr` | decimal | km | the length of sure ditch lines (`groft_sanns` at least 0.5) |
| `naer_groft_ha_myr` | decimal | ha | the area within 25 m of a sure ditch line |
| `naer_groft_andel_myr` | decimal | 0–1 | `naer_groft_ha_myr` / `areal_ha_myr` |
| `dybde_myr` | decimal | m | mean weighted by ditch length |
| `bredde_myr` | decimal | m | mean weighted by ditch length |
| `volum_myr` | decimal | m³ | the ditch volume |
| `sannsynlighet_myr` | decimal | 0–1 | mean weighted by ditch length |
| `usikkerhet_myr` | decimal | % | mean weighted by ditch length |
| `kronedekning_myr` | decimal | 0–1 | mean weighted by ditch length |
| `veg_hoyde_m_myr` | decimal | m | mean weighted by ditch length |
| `ingen_grofter_ha_myr` | decimal | ha | the area of the mire polygons with the density class "ingen påviste grøfter" |
| `lav_tetthet_ha_myr` | decimal | ha | the same for "lav grøftetetthet" |
| `middels_tetthet_ha_myr` | decimal | ha | the same for "middels grøftetetthet" |
| `hoy_tetthet_ha_myr` | decimal | ha | the same for "høy grøftetetthet" |
| `areal_ha_skog` … `veg_hoyde_m_skog` | decimal | | the same 13 fields as for mire, for the forest polygons |
| `organisk_areal_ha_skog` | decimal | ha | the area of forest on organic soil (`grunnforhold` = organiskeJordlag), likely former mire |
| `organisk_groft_km_skog` | decimal | km | the ditch length in forest on organic soil |

Mire polygons under 0.1 ha have no density class, so the four areas per density
class add up to slightly less than `areal_ha_myr`. The means are empty in
municipalities without ditch lines.

## grofter_sannsynlighet_norge_2006-2025_25833.tif

The band descriptions are stored in the file in Norwegian, as shown here.

| Band | Description in the file | Values |
| ---: | --- | --- |
| 1 | bakgrunn (sannsynlighet 0-100) — background probability | 0–100, 255 = no data |
| 2 | grøft (sannsynlighet 0-100) — ditch probability | 0–100, 255 = no data |
| 3 | bekk (sannsynlighet 0-100) — stream probability | 0–100, 255 = no data |
| 4 | laserår minus 2000 for laserdataene bak 50 cm terrengmodellen, oppløsning 50 m (0 = ingen laserdata) — laser year minus 2000 for the laser data behind the 50 cm terrain model, 50 m resolution (0 = no laser data) | 0 or 6–25 |
| 5 | alfa 0-254 (grøft dekkende fra 25 %, bekk høyst 25 % dekkende) — alpha 0–254 (ditch opaque from 25 %, stream at most 25 % opaque) | 0–254 (colour interpretation Alpha) |
