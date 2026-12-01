# The models

The three models that made the national prediction in 2026. The prediction is
the mean of the three (see [docs/method.md](../docs/method.md), the section on
the prediction).

| File | Training run | Seed | Checkpoint | val/F1 | Size |
| --- | --- | --- | --- | --- | --- |
| `grofter_dtm50cm_v102.pt` | version_102 | 42 | epoch 125, step 50 400 | 0.535 | 20.5 MB |
| `grofter_dtm50cm_v103.pt` | version_103 | 43 | epoch 113, step 45 600 | 0.537 | 20.5 MB |
| `grofter_dtm50cm_v104.pt` | version_104 | 44 | epoch 143, step 57 600 | 0.536 | 20.5 MB |

**What they are.** The same network and the same setup, only with different
seeds: a U-Net with an EfficientNet-B0 encoder (`segmentation_models_pytorch`),
working at 1 m, with a thin stem of two convolution layers that reads the 50 cm
terrain model. The inputs are the orthophoto (RGB) and the terrain model; the
output is three classes: background, ditch and stream. Each model has about 5.1
million parameters.

**Training.** The models were trained on 2026-10-15 and 16 with Field
Geospatial's framework GEOML, on ditches and streams (rivers and streams) from
FKB-Vann. Patches of 512 × 512 m were sampled from the whole country except
Kongsvinger, which was the validation area, for 150 epochs. The checkpoint used
is the one with the highest val/F1 (the mean F1 of the three classes in the
validation area) in each run.

**The files.** Weights only (a PyTorch `state_dict`, float32), without training
state. They are loaded with `grofter.predict.model.load_model`.
`scripts/export_models.py` made them from the training checkpoints and checked
that they load into the network without differences. Checksums (SHA-256):

```text
d32ed1011733ce62be4d85adf9829ee98c13479155aa73b3650d585405442c2c  grofter_dtm50cm_v102.pt
1ef2715c3b7894b32e79ea97f359b263759a217a1930f2b7a3cd7e9b4145380a  grofter_dtm50cm_v103.pt
da890531fa5a6fde434fda3da5beebf42a39669ecffa1c132651241e7aaebb89  grofter_dtm50cm_v104.pt
```
