"""Atención de T5 vendorizada de YourMT3 (engines/yourmt3/vendor_yourmt3/model/t5_attention.py): copia de la de
transformers 4.45 con caché en tuplas, para correr con transformers 4.57 sin cambiar la salida. La salida con pesos y
entradas fijos queda guardada en tests/fixtures/t5_attention_reference.json; para regenerarla tras un cambio querido:
`python tests/test_t5_attention.py` (escribe ese archivo). Necesita torch y transformers (extra `yourmt3`)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")

ROOT = Path(__file__).resolve().parent.parent
MODULE_FILE = ROOT / "engines" / "yourmt3" / "vendor_yourmt3" / "model" / "t5_attention.py"
REFERENCE_FILE = Path(__file__).resolve().parent / "fixtures" / "t5_attention_reference.json"


def load_module():
    spec = importlib.util.spec_from_file_location("zapada_t5_attention", MODULE_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def small_config(is_decoder: bool):
    from transformers import T5Config
    return T5Config(d_model=16, d_kv=4, num_heads=4, d_ff=32, num_layers=1, relative_attention_num_buckets=8,
                    relative_attention_max_distance=16, dropout_rate=0.0, is_decoder=is_decoder)


def compute_outputs() -> dict[str, list]:
    """Atención propia del codificador, del decodificador paso a paso con caché, y cruzada, con semilla fija."""
    module = load_module()
    torch.manual_seed(1234)
    encoder_layer = module.T5LayerSelfAttention(small_config(False), has_relative_attention_bias=True).eval()
    decoder_layer = module.T5LayerSelfAttention(small_config(True), has_relative_attention_bias=True).eval()
    cross_layer = module.T5LayerCrossAttention(small_config(True)).eval()
    encoder_input = torch.randn(2, 5, 16)
    decoder_input = torch.randn(2, 4, 16)
    with torch.no_grad():
        encoder_output = encoder_layer(encoder_input, use_cache=False)[0]
        length = decoder_input.shape[1]
        causal = torch.triu(torch.full((length, length), torch.finfo(torch.float32).min), diagonal=1)[None, None]
        full = decoder_layer(decoder_input, attention_mask=causal, use_cache=True)
        steps, cache = [], None
        for index in range(length):
            result = decoder_layer(decoder_input[:, index:index + 1], past_key_value=cache, use_cache=True)
            steps.append(result[0])
            cache = result[1]
        cross = cross_layer(decoder_input, encoder_output, use_cache=False)[0]
    return {
        "encoder": encoder_output.tolist(),
        "decoder_full": full[0].tolist(),
        "decoder_stepwise": torch.cat(steps, dim=1).tolist(),
        "cross": cross.tolist(),
    }


def test_la_atencion_da_la_salida_guardada():
    expected = json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))
    actual = compute_outputs()
    assert actual.keys() == expected.keys()
    for name, values in expected.items():
        assert torch.tensor(actual[name]).shape == torch.tensor(values).shape, name
        assert torch.allclose(torch.tensor(actual[name]), torch.tensor(values), atol=1e-6, rtol=0), name


def test_decodificar_paso_a_paso_con_cache_da_lo_mismo_que_de_una_vez():
    outputs = compute_outputs()
    assert torch.allclose(torch.tensor(outputs["decoder_stepwise"]), torch.tensor(outputs["decoder_full"]), atol=1e-5)


if __name__ == "__main__":
    REFERENCE_FILE.write_text(json.dumps(compute_outputs()), encoding="utf-8")
    print(f"Referencia escrita en {REFERENCE_FILE}")
