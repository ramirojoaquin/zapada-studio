# EfficientAT code (vendored)

Reduced copy of `models/mn/model.py`, `models/mn/block_types.py`, `models/mn/utils.py` and `models/preprocess.py` from
Florian Schmid's EfficientAT project (https://github.com/fschmid56/EfficientAT, commit
a425fdce92572e602a1d5634799bd9f1f2efa806), MIT license (see LICENSE). It is used only to classify the drum stem of
BS-Roformer-SW as drums or percussion with the `mn10_as_mAP_471.pt` checkpoint (release v0.0.1, AudioSet).

What was removed, without changing the layer names (the checkpoint loads as is): the download of pretrained weights, the
`print` calls, the heads the checkpoint does not use (attention and fully convolutional) and the spectrogram data
augmentation, which only runs when training. The Squeeze-and-Excitation blocks, the MLP head and the mel spectrogram are
the original ones.
Two changes for current torch and torchvision versions, with the same result: `Conv2dNormActivation` instead of
`ConvNormActivation` (the same layer, without the deprecation warning) and `torch.stft` with `return_complex=True` passed
through `torch.view_as_real` (the same numbers as `return_complex=False`).
