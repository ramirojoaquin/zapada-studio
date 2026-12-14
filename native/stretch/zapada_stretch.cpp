// C interface of Signalsmith Stretch for Zapada Studio (loaded with ctypes by src/zapada/audio/stretch.py).
//
// Every buffer is planar and contiguous: channel c of a block of n frames starts at buffer + c * n.
// The stretcher uses the default preset and transposes with a tonality limit of 8 kHz, without formant compensation.
#include "signalsmith-stretch/signalsmith-stretch.h"

#include <new>
#include <vector>

#if defined(_WIN32)
#define ZAPADA_STRETCH_EXPORT extern "C" __declspec(dllexport)
#else
#define ZAPADA_STRETCH_EXPORT extern "C" __attribute__((visibility("default")))
#endif

namespace {

constexpr float TONALITY_LIMIT_HZ = 8000;

struct PlanarBuffer {
	float *samples;
	int frames;

	float *operator[](int channel) const {
		return samples + size_t(channel) * size_t(frames);
	}
};

struct ConstPlanarBuffer {
	const float *samples;
	int frames;

	const float *operator[](int channel) const {
		return samples + size_t(channel) * size_t(frames);
	}
};

struct Stretcher {
	signalsmith::stretch::SignalsmithStretch<float> engine;
	int channels;
	float sampleRate;
};

}  // namespace

ZAPADA_STRETCH_EXPORT const char *zapada_stretch_version() {
	return "1.4.0";
}

ZAPADA_STRETCH_EXPORT Stretcher *zapada_stretch_create(int channels, double sampleRate) {
	if (channels <= 0 || sampleRate <= 0) return nullptr;
	Stretcher *stretcher = new (std::nothrow) Stretcher();
	if (stretcher == nullptr) return nullptr;
	stretcher->channels = channels;
	stretcher->sampleRate = float(sampleRate);
	stretcher->engine.presetDefault(channels, stretcher->sampleRate);
	return stretcher;
}

ZAPADA_STRETCH_EXPORT void zapada_stretch_destroy(Stretcher *stretcher) {
	delete stretcher;
}

ZAPADA_STRETCH_EXPORT void zapada_stretch_reset(Stretcher *stretcher) {
	stretcher->engine.reset();
}

ZAPADA_STRETCH_EXPORT void zapada_stretch_set_transpose_semitones(Stretcher *stretcher, double semitones) {
	stretcher->engine.setTransposeSemitones(float(semitones), TONALITY_LIMIT_HZ / stretcher->sampleRate);
}

ZAPADA_STRETCH_EXPORT int zapada_stretch_input_latency(Stretcher *stretcher) {
	return stretcher->engine.inputLatency();
}

ZAPADA_STRETCH_EXPORT int zapada_stretch_output_latency(Stretcher *stretcher) {
	return stretcher->engine.outputLatency();
}

ZAPADA_STRETCH_EXPORT int zapada_stretch_output_seek_length(Stretcher *stretcher, double playbackRate) {
	return stretcher->engine.outputSeekLength(float(playbackRate));
}

// Starts anew at the first frame of `input` (output_seek_length frames for the playback rate): the next output of
// zapada_stretch_process is aligned with that first frame.
ZAPADA_STRETCH_EXPORT void zapada_stretch_output_seek(Stretcher *stretcher, const float *input, int inputFrames) {
	stretcher->engine.outputSeek(ConstPlanarBuffer{input, inputFrames}, inputFrames);
}

// Consumes `inputFrames` and produces `outputFrames`: their ratio is the playback rate of this block.
ZAPADA_STRETCH_EXPORT void zapada_stretch_process(Stretcher *stretcher, const float *input, int inputFrames,
		float *output, int outputFrames) {
	stretcher->engine.process(ConstPlanarBuffer{input, inputFrames}, inputFrames, PlanarBuffer{output, outputFrames},
		outputFrames);
}

// Produces the remaining output without further input.
ZAPADA_STRETCH_EXPORT void zapada_stretch_flush(Stretcher *stretcher, float *output, int outputFrames,
		double playbackRate) {
	stretcher->engine.flush(PlanarBuffer{output, outputFrames}, outputFrames, float(playbackRate));
}
