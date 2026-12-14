"""Mel spectrogram of EfficientAT (models/preprocess.py), evaluation path only (no data augmentation)."""
import torch
import torch.nn as nn
import torchaudio


class AugmentMelSTFT(nn.Module):
    def __init__(self, n_mels=128, sr=32000, win_length=800, hopsize=320, n_fft=1024, fmin=0.0, fmax=None,
                 fmax_aug_range=2000):
        torch.nn.Module.__init__(self)
        self.win_length = win_length
        self.n_mels = n_mels
        self.n_fft = n_fft
        self.sr = sr
        self.fmin = fmin
        self.fmax = fmax if fmax is not None else sr // 2 - fmax_aug_range // 2
        self.hopsize = hopsize
        self.register_buffer('window', torch.hann_window(win_length, periodic=False), persistent=False)
        self.register_buffer("preemphasis_coefficient", torch.as_tensor([[[-.97, 1]]]), persistent=False)

    def forward(self, x):
        x = nn.functional.conv1d(x.unsqueeze(1), self.preemphasis_coefficient).squeeze(1)
        x = torch.view_as_real(torch.stft(x, self.n_fft, hop_length=self.hopsize, win_length=self.win_length,
                                          center=True, normalized=False, window=self.window, return_complex=True))
        x = (x ** 2).sum(dim=-1)
        mel_basis, _ = torchaudio.compliance.kaldi.get_mel_banks(self.n_mels, self.n_fft, self.sr, self.fmin,
                                                                 self.fmax, vtln_low=100.0, vtln_high=-500.,
                                                                 vtln_warp_factor=1.0)
        mel_basis = torch.as_tensor(torch.nn.functional.pad(mel_basis, (0, 1), mode='constant', value=0),
                                    device=x.device)
        melspec = torch.matmul(mel_basis, x)
        melspec = (melspec + 0.00001).log()
        return (melspec + 4.5) / 5.
