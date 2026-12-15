"""The small convolutional network our sound classifiers share, run in numpy, hears like the network it was trained
as."""
import numpy as np
import pytest

from zapada.audio.sound_network import SoundClassifier


def test_the_classifier_hears_like_the_network_it_was_trained_as(tmp_path):
    """The numpy forward (3x3 convolutions, 2x2 pooling, maximum over time, hidden layer) matches torch's."""
    torch = pytest.importorskip("torch")
    generator = torch.Generator().manual_seed(0)
    first = torch.nn.Conv2d(2, 3, 3, padding=1)
    second = torch.nn.Conv2d(3, 4, 3, padding=1)
    hidden = torch.nn.Linear(4 * 3, 5)
    output = torch.nn.Linear(5, 3)
    for layer in (first, second, hidden, output):
        for parameter in layer.parameters():
            parameter.data = torch.randn(parameter.shape, generator=generator)
    patches = torch.rand((4, 2, 6, 7), generator=generator)
    with torch.no_grad():
        features = torch.relu(second(torch.nn.functional.max_pool2d(torch.relu(first(patches)), 2))).amax(dim=3)
        embeddings = torch.relu(hidden(features.flatten(1)))
        expected = torch.sigmoid(output(embeddings)).numpy()
    path = tmp_path / "classifier.npz"
    np.savez(path, classes=np.array(["kick", "snare"]), thresholds=np.array([0.5, 2.0], np.float32),
             conv0_weight=first.weight.detach().numpy(), conv0_bias=first.bias.detach().numpy(),
             conv1_weight=second.weight.detach().numpy(), conv1_bias=second.bias.detach().numpy(),
             hidden_weight=hidden.weight.detach().numpy().T, hidden_bias=hidden.bias.detach().numpy(),
             output_weight=output.weight.detach().numpy().T, output_bias=output.bias.detach().numpy())
    classifier = SoundClassifier.from_file(path, ("kick", "snare"))
    judgement = classifier.judge(patches.numpy())
    assert np.allclose(judgement.probabilities, expected[:, :2], atol=1e-5)
    assert np.allclose(judgement.presence, expected[:, 2], atol=1e-5)
    assert np.allclose(judgement.embeddings, embeddings.numpy(), atol=1e-5)
    named = classifier.names(np.array([[0.6, 0.99], [0.4, 0.1]], np.float32))
    assert named.tolist() == [[True, False], [False, False]]  # snare never reached its precision: never named
    assert classifier.judge(patches.numpy()[:0]).probabilities.shape == (0, 2)


def test_a_network_with_an_unknown_class_is_refused(tmp_path):
    path = tmp_path / "classifier.npz"
    np.savez(path, classes=np.array(["kick", "didgeridoo"]), thresholds=np.zeros(2, np.float32),
             hidden_weight=np.zeros((2, 2), np.float32), hidden_bias=np.zeros(2, np.float32),
             output_weight=np.zeros((2, 3), np.float32), output_bias=np.zeros(3, np.float32))
    with pytest.raises(ValueError, match="didgeridoo"):
        SoundClassifier.from_file(path, ("kick", "snare"))
