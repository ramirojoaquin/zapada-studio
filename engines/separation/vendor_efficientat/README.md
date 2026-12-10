# Código de EfficientAT (vendorizado)

Copia reducida de `models/mn/model.py`, `models/mn/block_types.py`, `models/mn/utils.py` y `models/preprocess.py` del
proyecto EfficientAT de Florian Schmid (https://github.com/fschmid56/EfficientAT, commit
a425fdce92572e602a1d5634799bd9f1f2efa806), licencia MIT (ver LICENSE). Se usa solo para clasificar la pista de batería
de BS-Roformer-SW como batería o percusión con el checkpoint `mn10_as_mAP_471.pt` (release v0.0.1, AudioSet).

Qué se sacó, sin cambiar los nombres de las capas (el checkpoint carga tal cual): la descarga de pesos preentrenados,
los `print`, las cabezas que el checkpoint no usa (atención y totalmente convolucional) y el aumento de datos del
espectrograma, que solo corre al entrenar. Los bloques Squeeze-and-Excitation, la cabeza MLP y el espectrograma mel
son los del original.
Dos cambios para las versiones actuales de torch y torchvision, con el mismo resultado: `Conv2dNormActivation` en
lugar de `ConvNormActivation` (la misma capa, sin el aviso de obsoleta) y `torch.stft` con `return_complex=True` pasado
por `torch.view_as_real` (los mismos números que `return_complex=False`).
