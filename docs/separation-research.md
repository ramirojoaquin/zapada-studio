# Separation for any genre: orchestra, solo piano and an adaptive chain

Read-only research of 2026-12-10 (no weights were downloaded and nothing was installed). Every fact carries its source; what could not be confirmed is marked "unconfirmed". The MVSEP metrics use different validation sets depending on the model, and those sets are almost never named: they are not comparable with each other except within the same table.

Material in this record is described generically (for example "a pop song with brass"); no work is named.

## 1. Main points in 10 lines

1. There is no strong public model that separates orchestra instrument by instrument. The best dedicated models (MVSEP Strings, Wind, Brass, Woodwind, Piano, Choir, Keys, Organ) are from MVSEP and their weights are not published [M1][M2].
2. The most useful public option for orchestra is what we already have: Mega 53 (MIT) has acceptable family heads (bowed_strings 12.4 dB, double-bass 14.2, wind 8.6, strings 8.8, organ 10.4, keys 9.3, saxophone 8.9) and weak orchestral instrument heads (violin 3.1, viola 1.9, oboe 3.4, trombone 2.7, woodwind 3.3, synth 2.1) [M3].
3. The author of Mega says that per track it performs below MVSEP's specialized models, and MVSEP recommends using it to learn which instruments are present and then extracting each one with a specialized model [G1][M3].
4. New, under MIT license: the models of the X-LANCE system (SJTU), winner of the MSR Challenge 2025: one BS-RoFormer per stem for "orchestral elements", keyboards, synthesizers, percussion, guitars, bass, drums and voice, plus denoise and dereverb [X1][X2][X3].
5. Bowed strings: BS-RoFormer by gilliaan (strings 4.69 dB on MVSEP), but under CC BY-NC-SA 4.0 [H1][M4].
6. Solo piano: the best public option for extracting piano is BS-Roformer-SW (piano 7.83 dB in the MVSEP table), which we already use [M1][M5]. For cleaning: denoise by aufr33, crowd by aufr33 and viperx, and the MDX23C dereverb by aufr33 and jarredou, the only public one with evidence on instruments (4.81 dB with reverb on all tracks) [Z1][M6].
7. Instrument detection: Dasheng with AudioSet (49.7 mAP, Apache-2.0 code, GPL-3.0-or-later weights) or EfficientAT (MIT, 47.7 to 49.1 mAP) outperform PANNs and AST, and AudioSet has classes for Orchestra, String section, Brass, Woodwind, Accordion, Choir, Synthesizer, Timpani [D1][D2][D3]. For 7 families there are also binary classifiers already trained (ACMID, Apache-2.0) [D4].
8. Ghost stems: MVSEP says that Mega returns only the instruments detected but does not publish how; X-LANCE uses an RMS level rule; nothing public from Moises or Ableton [M3][X3][C1][C2].
9. Bandoneon: there is no dedicated public model and no AudioSet class of its own; the closest is the Mega accordion head (6.2 dB) [M3][D3].
10. Recommendation: a hierarchical chain with "instrument against the rest" models always on the mix, sub-splitters only on the track of their family, content verification with a tagger, and curation by energy (the one that already exists). Detail in section 8.

## 2. What we already cover

**Mega 53 (ZFTurbo, MVSEP), BS-RoFormer, MIT by repository, 1305 MiB** [G1]. Heads that matter for orchestra and other genres, "open-source model" column of the MVSEP table (the public model; the other column is an improved version that was not published) [M3]:

| Family | Head: SDR of the public model (dB) |
|---|---|
| Strings | bowed_strings 12.45; strings 8.82; double-bass 14.17; cello 5.04; violin 3.10; viola 1.86; harp 6.38 |
| Winds | wind 8.63; brass 6.70; woodwind 3.31; tuba 7.20; french-horn 5.26; trumpet 4.97; trombone 2.69; flute 6.21; clarinet 5.05; bassoon 4.66; oboe 3.36; saxophone 8.89 |
| Keyboards | organ 10.37; keys 9.30; digital-piano 7.96; piano 6.78; harpsichord 1.61; accordion 6.25; synth 2.05 |
| Percussion | congas 9.17; timpani 4.64; marimba 4.48; glockenspiel 3.66; tambourine 3.06; percussion 2.50; bells 1.12 |
| Plucked strings | electric-guitar 8.15; acoustic-guitar 5.00; ukulele 6.79; sitar 4.65; mandolin 4.43; banjo 3.16; guitar 2.57 |
| Others | harmonica 10.93; vocal 11.66 |

The validation set is not named [M3]. Notes from the author in the release: it asks for 16 GB of VRAM, the tracks do not add up to the mix because they overlap, and "filtering empty tracks" is the next step [G1]. In the app Mega runs in passes over the SW "other" stem, not over the mix (docs/app.md, section of `separate-others`).

**BS-Roformer-SW** (6 stems): in the MVSEP table it extracts piano at 7.83 dB and guitar at 9.05 dB, the best values in those tables [M1][M5]. That MVSEP's "BS Roformer SW" is identical to the public python-audio-separator checkpoint: unconfirmed. The jarredou repository on Hugging Face (BS-ROFO-SW-Fixed) returns 401, it is not public today.

**Do they cover orchestra well?** Partly, according to the published evidence:
- Families yes (bowed strings, winds as a group, double bass, organ), individual orchestral instruments no (violin, viola, oboe, trombone, woodwinds below 3.5 dB) [M3].
- MVSEP itself recommends specialized models after Mega [M3], and ZFTurbo repeats it [G1].
- Even with models trained on real orchestra, separating families in another room drops close to 0 dB on brass (The Spheres, 2026: brass -2.92 to 0.13 dB on one of its orchestral recordings; strings 9.44 dB in the same room as the training) [P1]. Expecting miracles on brass and woodwinds is not realistic with anything public.
- Risk of our own chain (unconfirmed, to test by ear): with orchestral music, SW may put double bass, cellos or tuba into "bass", harp or celesta into "piano" and choir into "voice", and Mega on "other" no longer sees them.

## 3. Case 1: orchestra and film music

| Model | Author | Architecture | Stems | Weights (URL) | Size | License | Published metrics | Load with our code |
|---|---|---|---|---|---|---|---|---|
| X-LANCE orch_mss + orch_mss1 | SJTU X-LANCE (Jinxuan Zhu and others) | BS-RoFormer dim 256, depth 12, 1 stem, started from SW | orchestral elements / rest | https://huggingface.co/chenxie95/xlance-msr-ckpt (orch_mss.pth, orch_mss1.pth) | 204 MB each | MIT (HF card and repository) [X2][X3]; trained with MoisesDB (CC BY-NC-SA 4.0) and RawStems (license "other") [X3][L1] | No SDR per track; the complete system was 1st in MSR Challenge 2025 (MMSNR 4.46, FAD 0.199, MOS 3.47) [X1][C3] | Architecture yes (BSRoformer); MSRKit .pth format, its keys must be converted to MSST (unconfirmed) |
| X-LANCE key_mss, syn_mss(+1), perc_mss(+1) | X-LANCE | same | keyboards, synthesizers, percussion | same repository | 204 MB each | MIT | no SDR per track | same |
| BS-RoFormer Bowed Strings v2 | gilliaan | BS-RoFormer | strings / other | https://huggingface.co/gilliaan/Stem-Separation-Models/tree/main/BowedStrings/BandSplitRoformer | 303 MB | CC BY-NC-SA 4.0 [H1] | strings 4.69 dB on MVSEP Bowed Strings (set not named) [M4] | Yes, BS-RoFormer MSST |
| Mega 53 (already installed) | ZFTurbo, MVSEP | BS-RoFormer | 53 heads | already in `separation_models.json` | 1305 MiB | MIT | table in section 2 [M3] | Yes |
| MDX23C Orchestra Experimental | Verosment | MDX23C | orch / inst | only on a third-party mirror: https://huggingface.co/noblebarkrr/mvsepless_resources (mdx23c/mdx23c_orch_verosment.ckpt) | 448 MB | no declared license; origin unconfirmed | none | Yes, MDX23C through audio-separator |
| Banquet (query-bandit) | Watcharasupat and Lerch | BandSplit with PaSST query | any instrument given an example audio | https://zenodo.org/records/13694558 (ev-pre-aug.ckpt) | 645.5 MB | code MIT, weights CC BY-NC-SA 4.0 [B1][B2] | no SDR in the README; it says it beats HTDemucs 6s on guitar and piano [B1] | No, own code |
| SynthSOD Baseline | repertorium (García-Martínez and others) | X-UMX, 4 models by family | strings, woodwinds, brass, percussion | https://github.com/repertorium/SynthSOD-Baseline/releases/tag/pretrained-models | 734 MiB (zip) | AGPL-3.0 [S1] | more than 2 dB on strings, brass except horn, and oboe [P2]; 6.84 dB strings, 1.79 woodwinds, 0.03 brass on a classical orchestral recording set [P1] | No, Asteroid X-UMX |
| SATB choir (Choirsep) | Dry Paint Dealer Undr | HTDemucs4, SCNet, SCNet Masked | soprano, alto, tenor, bass | only the noblebarkrr mirror (htdemucs/demucs4_choirsep.ckpt, scnet/...) | 110 MB (HTDemucs) | unconfirmed | MVSEP SATB (other version): SCNet Masked 5.28/2.80/4.56/3.64 dB [M1] | HTDemucs custom: unconfirmed; SCNet no |

MVSEP models for orchestra, without public weights (reference of what is possible): Wind 9.82 dB (Wind set), Strings 5.41 dB, Saxophone 9.77 dB, Organ 5.08 dB, plus Brass, Woodwind, Violin, Viola, Cello, Flute, Trumpet, Harp, Choir, Keys without metrics [M2][M4]. Not recommended because they cannot be downloaded.

## 4. Case 2: solo piano

| Model | Author | Architecture | Purpose | Weights (URL) | Size | License | Metrics | Load with our code |
|---|---|---|---|---|---|---|---|---|
| BS-Roformer-SW (already installed) | jarredou | BS-RoFormer | piano against the rest | already in `separation_models.json` | 699 MB | no declared license | piano 7.83 dB (MVSEP Piano table) [M1] | Yes |
| Mega 53, piano, digital-piano, keys heads | ZFTurbo | BS-RoFormer | piano and keyboard family | already installed | 1305 MiB | MIT | piano 6.78; digital-piano 7.96; keys 9.30 [M3] | Yes |
| Denoise aufr33 (normal and aggressive) | aufr33 | Mel-Band RoFormer | background noise | https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v.1.0.7 | 870 MiB each | MIT repository, no own license for the weights | SDR 27.99 and 27.98 according to the file name [Z1] | Yes through audio-separator (it is in its catalog) |
| Crowd aufr33 and viperx | aufr33, viperx | Mel-Band RoFormer | claps and audience | https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v.1.0.4 | 870 MiB | MIT repository | crowd 8.71 according to the file [Z1]; 6.07 on the MVSEP Crowd set [M1] | Yes through audio-separator |
| MDX23C De-Reverb | aufr33 and jarredou | MDX23C | reverb of the full mix | https://github.com/nomadkaraoke/python-audio-separator/releases/tag/model-configs (MDX23C-De-Reverb-aufr33-jarredou.ckpt); the original jarredou repository returns 404 | 448 MB | no declared license | 4.81 dB with reverb on all tracks (80 tracks), 6.18 dB vocals only [M6] | Yes through audio-separator |
| Dereverb anvuew (Mel and BS) | anvuew | Mel/BS-RoFormer | voice reverb, not instrument reverb | https://huggingface.co/anvuew/dereverb_bs_roformer, https://huggingface.co/anvuew/dereverb_mel_band_roformer | 204 to 913 MB | GPL-3.0 [H2] | BS 8.80 dB vocals only but 4.28 dB with reverb on all tracks [M6] | Yes |
| MDX-Net 6 stems "only piano" | anvuew | MDX-Net ONNX | piano / other | only the noblebarkrr mirror (mdxnet/mdx_6s_piano_anvuew.onnx) | 27 MB | unconfirmed | none | Yes (MDX) |
| SCNet Jazz (piano, bass, drums, others) | Joris Vaneyghen | SCNet | jazz | https://huggingface.co/jorisvaneyghen/SCNet | unconfirmed | MIT [H3] | none published | No (SCNet is not in audio-separator 0.49.1) |
| Piano-Separation-Model-small | tjpurdy | own, 8.8 M parameters | piano | https://huggingface.co/tjpurdy/Piano-Separation-Model-small | unconfirmed | CC BY-NC 4.0 | none | No |

The best MVSEP dereverb for all tracks ("MVSep Team BSRoformer", 7.87 dB) is not public [M6]. None of the public ones was trained or measured with piano: it must be decided by ear.

## 5. Other families for the adaptive chain (any genre)

| Family | Public option | License | Published metric | Source |
|---|---|---|---|---|
| Voice and choirs | BS-RoFormer Karaoke by becruily (already installed); Mega vocal 11.66 | no license; MIT | see [M3] | already in the app |
| Choir by voices | Choirsep SATB (section 3) only on the vocals track | unconfirmed | MVSEP requires isolated voices [M1] | [M1] |
| Drums by pieces | MDX23C DrumSep (already installed), only on the drums track | no license | MVSEP requires isolated drums [M1] | [M1] |
| Latin percussion | Mega congas 9.17, tambourine 3.06, percussion 2.50; X-LANCE perc_mss | MIT | [M3]; no SDR [X1] | [M3][X2] |
| Guitars | SW guitar 9.05; Mega electric-guitar 8.15, acoustic-guitar 5.00; Mel-RoFormer Guitar by becruily | becruily: no declared license (the HF card has none) | [M1][M3] | https://huggingface.co/becruily/mel-band-roformer-guitar |
| Bandoneon and accordion | Mega accordion 6.25 | MIT | [M3] | no dedicated public model |
| Keyboards, organ, synths | X-LANCE key_mss and syn_mss; Mega organ 10.37, keys 9.30, synth 2.05 | MIT | [M3] | [X2] |
| Saxophone | Demucs v3 by xavriley (Filosax) | MIT (HF card) | 14.22 dB according to the file name, Filosax set | https://huggingface.co/xavriley/demucs_v3_saxophone_separation |
| Woodwinds (UVR) | VR 17_HP-Wind_Inst-UVR | unconfirmed | none | audio-separator catalog |
| Electronic music | SW and Mega; synth is the weakest Mega head (2.05) | | [M3] | |

## 6. Detecting which instruments are present

| Option | License | Metric | Weights | Comment |
|---|---|---|---|---|
| Dasheng base + AudioSet | code Apache-2.0, weights GPL-3.0-or-later | AudioSet 49.7 mAP [D1] | https://zenodo.org/records/13315686/files/dasheng_audioset_mAP497.pt (344 MB) [D5] | pip package `dasheng`; GPL weights compatible with the app |
| ACMID cleaners (on Dasheng) | Apache-2.0 [D4] | 2.39 dB improvement when cleaning data; no per-class precision published | https://github.com/scottishfold0621/ACMID/tree/main/model (7 heads of 2.9 MB) | binary by family: acoustic guitar, electric, bass, drums, piano, strings, winds; threshold 0.995 in its README |
| EfficientAT (MobileNet and DyMN) | MIT [D2] | dymn10_as 47.7; mn40_as_ext 48.7; dymn20_as 49.1 mAP | GitHub releases of the fschmid56/EfficientAT repository | light (10.6 M parameters dymn10); OpenMIC fine-tune included; DyMN-L 0.855 mAP on OpenMIC according to an aggregator (unconfirmed in the paper) [D6] |
| BEATs | MIT | 50.6 mAP on AudioSet-2M according to the abstract [D7] | OneDrive (no published sha) | awkward download |
| PaSST | Apache-2.0 | OpenMIC 0.843 mAP [D6] | the author's GitHub | the encoder Banquet uses |
| AST | BSD-3-Clause | 0.459 mAP for one model, 0.485 ensemble [D8] | Dropbox | |
| PANNs Cnn14 | code MIT; weights license unconfirmed | 0.431 mAP (0.439 Wavegram-Logmel) [D9] | https://zenodo.org/record/3987831 | the oldest |
| Energy of the Mega heads | MIT | already measured in the app | already installed | it is what MVSEP does to choose tracks [M3]; expensive (passes in 8 GB) |

Useful AudioSet classes (from the PANNs list): Orchestra, String section, Bowed string instrument, Violin, Cello, Double bass, Pizzicato, Brass instrument, French horn, Trumpet, Trombone, Wind instrument, Flute, Saxophone, Clarinet, Accordion, Choir, Synthesizer, Organ, Hammond organ, Piano, Electric piano, Harpsichord, Timpani, Tabla, Steelpan, Marimba, Glockenspiel, Vibraphone, Drum kit, Drum machine [D3]. There is no "Bandoneon" [D3]. OpenMIC-2018 has 20 instruments and serves for measuring [D10].

## 7. How others avoid ghost stems

- MVSEP, Mega 53: "returns only the detected instruments"; the method is not published (unconfirmed whether it is energy, threshold or classifier) [M3][M4].
- ZFTurbo: the filtering of empty tracks is not in the public code, it is "the next step" [G1].
- X-LANCE: measures the RMS in dB of each output and discards the dereverb if it drops more than 10 dB [X3].
- MVSEP sets input conditions: DrumSep only with isolated drums, SATB only with isolated voices, and offers a mode that isolates first [M1].
- Moises and Ableton: nothing public about empty tracks (unconfirmed) [C1][C2].
- Zapada already does more than what is published: level relative to the pass (-15 dB), absolute floor (-50 dBFS), grouping by similarity and detection of shadows or containment (`src/zapada/separation/curation.py`).

## 8. Proposed adaptive chain (proposal of the author of these notes, to validate by ear)

Principle, with the evidence behind it: the "instrument against the rest" models were trained with mixes, and X-LANCE runs each one on the mix, not in cascade [X3]; the sub-splitters (DrumSep, SATB) were trained with the isolated family and MVSEP requires it that way [M1]. Each chained mask adds artifacts, so nothing is separated twice except a sub-splitter over its family.

1. **Analysis (seconds, CPU or small GPU).** Tagger (Dasheng-AudioSet or EfficientAT dymn) over 10 s windows of the mix: presence profile by family (voice, choir, strings, winds, brass, piano, organ, accordion, synths, percussion, guitars, claps and audience). It replaces CLAP.
2. **Cleaning of the mix, only if needed.** Denoise by aufr33 if the profile marks noise; crowd if it marks claps or audience. Always on the mix, before separating (X-LANCE order) [X3].
3. **Base separation.** SW on the clean mix (vocals, drums, bass, guitar, piano, others), as today.
4. **Specialists on the mix, according to the profile.** Orchestra: X-LANCE orch; keyboards and synths: X-LANCE key and syn; non-drum percussion: X-LANCE perc; strings: Mega bowed_strings or gilliaan (if its license is accepted); winds: Mega wind, brass, woodwind. Mega runs on the mix when the profile is orchestral (today it runs on "other").
5. **Sub-splitters on their family.** DrumSep on drums, karaoke on voice, SATB on choir; Mega heads by instrument (violin, cello, flute) on the track of their family: outside their training, to test.
6. **Reconciliation.** What two specialists share (X-LANCE orch against Mega strings, SW bass against Mega double-bass) is resolved with the existing curation (similarity and containment); "others" is recomputed as the mix minus the sum of what is kept, so everything still adds up to the mix.
7. **Verification of each track.** Energy (the current one) and also the tagger over the active spans of the track: it is shown only if the expected class passes a threshold and lasts a minimum; for the 7 ACMID families, their binary classifier. If it fails, the track is folded into "others".
8. **Post-processing.** Dereverb only on voice, with the X-LANCE rule (if it drops more than 10 dB, it is discarded) [X3].

## 9. What to test by ear first

Orchestra and film (in this order):
1. Without downloading anything: Mega 53 on the full mix (not on "other") and listen to bowed_strings, wind, brass, woodwind, double-bass, timpani, harp, piano, vocal (choir). Compare it with the current chain (SW and Mega on "other") to see how much of bass, piano and voice SW takes.
2. X-LANCE orch_mss followed by orch_mss1 (as they chain them) on the mix, plus key_mss and perc_mss; then Mega heads on the orch track to split it into strings, brass and woodwinds.
3. Only to compare and to decide the license: gilliaan Bowed Strings v2 on the mix against Mega bowed_strings.

Solo piano (in this order):
1. SW on the mix and listen to the piano track against the original; if there is audience, aufr33 crowd first.
2. Denoise by aufr33 (normal, then aggressive) on the mix and SW afterwards; compare against 1.
3. MDX23C De-Reverb on the piano track, with the 10 dB rule; and the Mega piano head against the SW one.

Any genre (to validate detection): pass 10 varied works (tango with bandoneon, cumbia, folk, jazz, electronic, orchestral, choral) through Dasheng and EfficientAT and compare their labels against the energy of the Mega heads and against what the maintainer hears.

## 10. What is missing to load them into the app

- **BS-RoFormer of MSST** (gilliaan, Mega): the app already loads them with `vendor_msst/bs_roformer.py` (like `mega_model.py`). Whether audio-separator 0.49.1 accepts a checkpoint that is not in its catalog: unconfirmed.
- **X-LANCE**: the .pth files are MSRKit, not MSST. Their keys must be mapped to the vendored `BSRoformer` (the dim 256, depth 12 configuration matches). A conversion already exists on a third-party mirror (noblebarkrr), but the app's rule is not to download from mirrors: we must convert it ourselves from https://huggingface.co/chenxie95/xlance-msr-ckpt and pin sha256.
- **Mel-Band RoFormer** (denoise, crowd, anvuew dereverb, becruily guitar): audio-separator loads them; the vendored code has no `mel_band_roformer.py` (copy it from MSST, MIT).
- **MDX23C** (dereverb, Verosment orchestra): audio-separator loads them.
- **SCNet** (Choirsep, Jazz): not in audio-separator 0.49.1; it would have to be vendored from MSST.
- **Custom Demucs** (xavriley saxophone, Choirsep HTDemucs): unconfirmed whether audio-separator accepts them outside its catalog.
- **Tagger**: new dependency (`dasheng`, Apache-2.0, or the EfficientAT code, MIT), with an entry in `credits.py` and `docs/licenses.md`.
- **Each model**: an entry in `src/zapada/runtime/separation_models.json` with origin, sha256, size and license; new tracks in `docs/formats.md`.
- **VRAM**: the development machine has an RTX 3070 with 8 GB. Mega asks for 16 GB according to its author and in the app it runs in passes [G1]; X-LANCE says inference on a 4090 [X3]. No new model has published VRAM: measure each one.

## 11. Licenses: what the maintainer decides

- Compatible with GPL-3.0-or-later: X-LANCE (MIT), Mega (MIT), Dasheng (weights GPL-3.0-or-later), anvuew (GPL-3.0), SynthSOD (AGPL-3.0), EfficientAT and BEATs (MIT), PaSST (Apache-2.0), ACMID (Apache-2.0), xavriley saxophone (MIT), Jazz SCNet (MIT).
- Non-commercial: gilliaan (CC BY-NC-SA 4.0), Banquet (CC BY-NC-SA 4.0), Piano-Separation-Model-small (CC BY-NC 4.0).
- No declared license (same as the SW, karaoke and DrumSep that we already use): MDX23C dereverb, becruily guitar, Verosment orchestra, Choirsep, anvuew MDX-Net.
- X-LANCE declares MIT but was trained with MoisesDB (CC BY-NC-SA 4.0) [L1]: the effect of the dataset license on the weights is not resolved.

## Sources

- [M1] MVSEP, algorithm list: https://mvsep.com/en/algorithms (and page 2: https://mvsep.com/en/algorithms?page=2)
- [M2] MVSEP, news 58, 62, 64, 65, 67: https://mvsep.com/news/58?lang=en, https://mvsep.com/news/64?lang=en, https://mvsep.com/news/65?lang=en, https://mvsep.com/news/67?lang=en
- [M3] MVSEP, Mega 53 stems, table per head and recommendation: https://de.mvsep.com/algorithms/135
- [M4] MVSEP, news 70 (gilliaan 4.69 dB and Mega only with detected instruments): https://mvsep.com/news/70?lang=en
- [M5] MVSEP, news 56 (piano models): https://mvsep.com/news/56?lang=en
- [M6] MVSEP, Reverb Removal with tables of 27 and 80 tracks: https://de.mvsep.com/algorithms/46
- [G1] ZFTurbo, release v1.0.21 of Mega 53: https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v1.0.21
- [Z1] ZFTurbo, pretrained models of MSST: https://github.com/ZFTurbo/Music-Source-Separation-Training/blob/main/docs/pretrained_models.md
- [X1] X-LANCE paper, MSR 2025: https://arxiv.org/abs/2602.09042
- [X2] X-LANCE weights (MIT): https://huggingface.co/chenxie95/xlance-msr-ckpt
- [X3] X-LANCE code (MIT), system_card.md and ans.py: https://github.com/ModistAndrew/xlance-msr
- [C3] MSR Challenge, results: https://msrchallenge.com/
- [H1] gilliaan, models (CC BY-NC-SA 4.0): https://huggingface.co/gilliaan/Stem-Separation-Models
- [H2] anvuew, dereverb (GPL-3.0): https://huggingface.co/anvuew/dereverb_bs_roformer
- [H3] Joris Vaneyghen, SCNet jazz (MIT): https://huggingface.co/jorisvaneyghen/SCNet
- [B1] Banquet, code: https://github.com/kwatcharasupat/query-bandit
- [B2] Banquet, weights on Zenodo: https://zenodo.org/records/13694558
- [S1] SynthSOD Baseline (AGPL-3.0): https://github.com/repertorium/SynthSOD-Baseline
- [P1] The Spheres Dataset (2026): https://arxiv.org/html/2511.21247v2
- [P2] SynthSOD: https://arxiv.org/html/2409.10995v1
- [L1] MoisesDB, license: https://github.com/moises-ai/moises-db
- [D1] Dasheng: https://github.com/XiaoMi/dasheng
- [D2] EfficientAT: https://github.com/fschmid56/EfficientAT
- [D3] AudioSet classes (PANNs list): https://github.com/qiuqiangkong/audioset_tagging_cnn/blob/master/metadata/class_labels_indices.csv
- [D4] ACMID: https://github.com/scottishfold0621/ACMID and https://arxiv.org/abs/2510.07840
- [D5] Dasheng weights (GPL-3.0-or-later): https://zenodo.org/records/13315686
- [D6] OpenMIC-2018, results table (aggregator): https://hyper.ai/kr/sota/tasks/instrument-recognition/benchmark/instrument-recognition-on-openmic-2018
- [D7] BEATs: https://arxiv.org/abs/2212.09058 and https://github.com/microsoft/unilm/tree/master/beats
- [D8] AST: https://github.com/YuanGongND/ast
- [D9] PANNs: https://github.com/qiuqiangkong/audioset_tagging_cnn
- [D10] OpenMIC-2018: https://zenodo.org/records/1432913
- [C1] Moises, Hi-Fi stem separation: https://moises.ai/features/hi-fi-stem-separation
- [C2] Ableton Live 12, Stem Separation: https://www.ableton.com/en/live-manual/12/stem-separation/
- Third-party mirror consulted only to discover models (do not use it for downloads): https://huggingface.co/noblebarkrr/mvsepless_resources
