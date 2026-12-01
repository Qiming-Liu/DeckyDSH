"""Speech recognition that stays loaded while the player talks.

Run by the system Python (`python3 asr_worker.py '<config json>'`), not imported
by the plugin: the engine is native code, and a crash in it must end this
process, not Decky's, which every plugin shares. It loads SenseVoice and the
Silero VAD once through sherpa-onnx's C API, then reads the recorder's growing
WAV file as the player speaks. The VAD cuts the speech into segments, each is
recognized once and kept, so a preview only recognizes the speech since the last
segment, and stopping only has the last bit left.

One JSON request per line on stdin, one JSON reply per line on stdout:
  {"op": "begin", "wav": path}  a new recording (no reply)
  {"op": "preview"}             -> {"segments": [...], "partial": "..."}
  {"op": "finish"}              -> {"segments": [...]} once the recorder has stopped
  {"op": "end"}                 drop the recording (no reply)
The first line written is {"ready": true} or {"error": "..."}. The process ends
when stdin closes. The structures below mirror sherpa-onnx's c-api.h for the
engine version in runtime/voice.json; the config names that version and the
library is checked against it before anything else is used.
"""
from __future__ import annotations

import array
import ctypes
import json
import os
import sys

SAMPLE_RATE = 16000
# The VAD's own defaults in sherpa-onnx, as the command-line recognizer uses them.
VAD_THRESHOLD = 0.5
VAD_MIN_SILENCE = 0.5
VAD_MIN_SPEECH = 0.25
VAD_WINDOW = 512
VAD_MAX_SPEECH = 20.0
VAD_BUFFER_SECONDS = 180.0
# Silence kept before speech that may be starting, in samples.
TAIL_KEEP = 2 * SAMPLE_RATE
# A partial segment shorter than this is not worth recognizing yet.
MIN_PARTIAL = int(0.3 * SAMPLE_RATE)

c_char_p, c_int32, c_float = ctypes.c_char_p, ctypes.c_int32, ctypes.c_float
c_float_p = ctypes.POINTER(c_float)


def _struct(name, fields):
    return type(name, (ctypes.Structure,), {"_fields_": fields})


def _strings(*names):
    return [(name, c_char_p) for name in names]


def _model(name):
    return _struct(name, _strings("model"))


FeatureConfig = _struct("FeatureConfig", [("sample_rate", c_int32), ("feature_dim", c_int32)])
TransducerConfig = _struct("TransducerConfig", _strings("encoder", "decoder", "joiner"))
WhisperConfig = _struct("WhisperConfig", _strings("encoder", "decoder", "language", "task") + [
    ("tail_paddings", c_int32), ("enable_token_timestamps", c_int32), ("enable_segment_timestamps", c_int32)])
SenseVoiceConfig = _struct("SenseVoiceConfig", _strings("model", "language") + [("use_itn", c_int32)])
MoonshineConfig = _struct("MoonshineConfig", _strings(
    "preprocessor", "encoder", "uncached_decoder", "cached_decoder", "merged_decoder"))
FireRedAsrConfig = _struct("FireRedAsrConfig", _strings("encoder", "decoder"))
CanaryConfig = _struct("CanaryConfig", _strings("encoder", "decoder", "src_lang", "tgt_lang") + [("use_pnc", c_int32)])
FunAsrNanoConfig = _struct("FunAsrNanoConfig", _strings(
    "encoder_adaptor", "llm", "embedding", "tokenizer", "system_prompt", "user_prompt") + [
    ("max_new_tokens", c_int32), ("temperature", c_float), ("top_p", c_float), ("seed", c_int32),
    ("language", c_char_p), ("itn", c_int32), ("hotwords", c_char_p)])
Qwen3AsrConfig = _struct("Qwen3AsrConfig", _strings("conv_frontend", "encoder", "decoder", "tokenizer") + [
    ("max_total_len", c_int32), ("max_new_tokens", c_int32), ("temperature", c_float), ("top_p", c_float),
    ("seed", c_int32), ("hotwords", c_char_p)])
CohereConfig = _struct("CohereConfig", _strings("encoder", "decoder", "language") + [
    ("use_punct", c_int32), ("use_itn", c_int32)])

OfflineModelConfig = _struct("OfflineModelConfig", [
    ("transducer", TransducerConfig),
    ("paraformer", _model("ParaformerConfig")),
    ("nemo_ctc", _model("NemoCtcConfig")),
    ("whisper", WhisperConfig),
    ("tdnn", _model("TdnnConfig")),
    ("tokens", c_char_p), ("num_threads", c_int32), ("debug", c_int32), ("provider", c_char_p),
    ("model_type", c_char_p), ("modeling_unit", c_char_p), ("bpe_vocab", c_char_p), ("telespeech_ctc", c_char_p),
    ("sense_voice", SenseVoiceConfig),
    ("moonshine", MoonshineConfig),
    ("fire_red_asr", FireRedAsrConfig),
    ("dolphin", _model("DolphinConfig")),
    ("zipformer_ctc", _model("ZipformerCtcConfig")),
    ("canary", CanaryConfig),
    ("wenet_ctc", _model("WenetCtcConfig")),
    ("omnilingual", _model("OmnilingualConfig")),
    ("medasr", _model("MedAsrConfig")),
    ("funasr_nano", FunAsrNanoConfig),
    ("fire_red_asr_ctc", _model("FireRedAsrCtcConfig")),
    ("qwen3_asr", Qwen3AsrConfig),
    ("cohere_transcribe", CohereConfig),
])
OfflineRecognizerConfig = _struct("OfflineRecognizerConfig", [
    ("feat_config", FeatureConfig),
    ("model_config", OfflineModelConfig),
    ("lm_config", _struct("OfflineLmConfig", [("model", c_char_p), ("scale", c_float)])),
    ("decoding_method", c_char_p), ("max_active_paths", c_int32), ("hotwords_file", c_char_p),
    ("hotwords_score", c_float), ("rule_fsts", c_char_p), ("rule_fars", c_char_p), ("blank_penalty", c_float),
    ("hr", _struct("HomophoneReplacerConfig", _strings("dict_dir", "lexicon", "rule_fsts"))),
])
_VadModel = [("model", c_char_p), ("threshold", c_float), ("min_silence_duration", c_float),
             ("min_speech_duration", c_float), ("window_size", c_int32), ("max_speech_duration", c_float)]
VadModelConfig = _struct("VadModelConfig", [
    ("silero_vad", _struct("SileroVadConfig", _VadModel)),
    ("sample_rate", c_int32), ("num_threads", c_int32), ("provider", c_char_p), ("debug", c_int32),
    ("ten_vad", _struct("TenVadConfig", _VadModel)),
])
SpeechSegment = _struct("SpeechSegment", [("start", c_int32), ("samples", c_float_p), ("n", c_int32)])
# Only the leading text field is read; the rest of the result is left to the library.
RecognizerResult = _struct("RecognizerResult", [("text", c_char_p)])


def _bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = list(arguments)
    return function


class Engine:
    """The loaded recognizer and VAD, and the speech of the current recording."""

    def __init__(self, config: dict):
        lib_dir = config["lib_dir"]
        # The C API library finds onnxruntime next to it only if it is loaded first.
        ctypes.CDLL(os.path.join(lib_dir, "libonnxruntime.so"), mode=ctypes.RTLD_GLOBAL)
        lib = ctypes.CDLL(os.path.join(lib_dir, "libsherpa-onnx-c-api.so"))
        version = _bind(lib, "SherpaOnnxGetVersionStr", c_char_p)().decode()
        if version != config["engine"]:
            raise RuntimeError(f"sherpa-onnx {version} is not the {config['engine']} these structures mirror")
        void_p = ctypes.c_void_p
        self._create_stream = _bind(lib, "SherpaOnnxCreateOfflineStream", void_p, void_p)
        self._accept = _bind(lib, "SherpaOnnxAcceptWaveformOffline", None, void_p, c_int32, c_float_p, c_int32)
        self._decode = _bind(lib, "SherpaOnnxDecodeOfflineStream", None, void_p, void_p)
        self._result = _bind(lib, "SherpaOnnxGetOfflineStreamResult", ctypes.POINTER(RecognizerResult), void_p)
        self._free_result = _bind(lib, "SherpaOnnxDestroyOfflineRecognizerResult", None, ctypes.POINTER(RecognizerResult))
        self._free_stream = _bind(lib, "SherpaOnnxDestroyOfflineStream", None, void_p)
        self._vad_accept = _bind(lib, "SherpaOnnxVoiceActivityDetectorAcceptWaveform", None, void_p, c_float_p, c_int32)
        self._vad_empty = _bind(lib, "SherpaOnnxVoiceActivityDetectorEmpty", c_int32, void_p)
        self._vad_detected = _bind(lib, "SherpaOnnxVoiceActivityDetectorDetected", c_int32, void_p)
        self._vad_front = _bind(lib, "SherpaOnnxVoiceActivityDetectorFront", ctypes.POINTER(SpeechSegment), void_p)
        self._vad_pop = _bind(lib, "SherpaOnnxVoiceActivityDetectorPop", None, void_p)
        self._vad_flush = _bind(lib, "SherpaOnnxVoiceActivityDetectorFlush", None, void_p)
        self._vad_reset = _bind(lib, "SherpaOnnxVoiceActivityDetectorReset", None, void_p)
        self._free_segment = _bind(lib, "SherpaOnnxDestroySpeechSegment", None, ctypes.POINTER(SpeechSegment))

        # The strings must outlive the calls that read them.
        self._keep = [value.encode() for value in (config["model"], config["tokens"], config["language"], config["vad"])]
        model, tokens, language, vad_model = self._keep
        recognizer = OfflineRecognizerConfig()
        recognizer.feat_config.sample_rate = SAMPLE_RATE
        recognizer.feat_config.feature_dim = 80
        recognizer.model_config.tokens = tokens
        recognizer.model_config.num_threads = int(config["threads"])
        recognizer.model_config.provider = b"cpu"
        recognizer.model_config.sense_voice.model = model
        recognizer.model_config.sense_voice.language = language
        recognizer.model_config.sense_voice.use_itn = 1
        recognizer.decoding_method = b"greedy_search"
        recognizer.max_active_paths = 4
        self._recognizer = _bind(lib, "SherpaOnnxCreateOfflineRecognizer", void_p,
                                 ctypes.POINTER(OfflineRecognizerConfig))(ctypes.byref(recognizer))
        if not self._recognizer:
            raise RuntimeError("the speech model could not be loaded")
        vad = VadModelConfig()
        vad.silero_vad.model = vad_model
        vad.silero_vad.threshold = VAD_THRESHOLD
        vad.silero_vad.min_silence_duration = VAD_MIN_SILENCE
        vad.silero_vad.min_speech_duration = VAD_MIN_SPEECH
        vad.silero_vad.window_size = VAD_WINDOW
        vad.silero_vad.max_speech_duration = VAD_MAX_SPEECH
        vad.sample_rate = SAMPLE_RATE
        vad.num_threads = 1
        vad.provider = b"cpu"
        self._vad = _bind(lib, "SherpaOnnxCreateVoiceActivityDetector", void_p, ctypes.POINTER(VadModelConfig),
                          c_float)(ctypes.byref(vad), VAD_BUFFER_SECONDS)
        if not self._vad:
            raise RuntimeError("the voice activity model could not be loaded")
        self.begin(None)

    def begin(self, wav: str | None) -> None:
        self._vad_reset(self._vad)
        self.wav = wav
        self.offset: int | None = None  # where the samples start in the file, then how far they were read
        self.carry = b""  # half a sample left over from the last read
        self.unfed = array.array("f")  # samples short of a whole VAD window
        self.read_samples = 0  # samples fed to the VAD so far
        self.segments: list[str] = []
        # Samples after the last finished segment, from absolute sample `tail_start`.
        self.tail = array.array("f")
        self.tail_start = 0

    def recognize(self, samples, count: int) -> str:
        stream = self._create_stream(self._recognizer)
        try:
            self._accept(stream, SAMPLE_RATE, samples, count)
            self._decode(self._recognizer, stream)
            result = self._result(stream)
            try:
                return (result.contents.text or b"").decode(errors="replace").strip()
            finally:
                self._free_result(result)
        finally:
            self._free_stream(stream)

    def _read(self) -> None:
        """Feed what the recorder wrote since the last read to the VAD."""
        if not self.wav:
            return
        try:
            with open(self.wav, "rb") as recording:
                if self.offset is None:
                    start = recording.read(4096).find(b"data", 12)
                    if start < 0:
                        return
                    self.offset = start + 8
                recording.seek(self.offset)
                data = recording.read()
        except OSError:
            return
        self.offset += len(data)
        data = self.carry + data
        usable = len(data) - len(data) % 2
        self.carry = data[usable:]
        if not usable:
            return
        pcm = array.array("h", data[:usable])
        if sys.byteorder != "little":
            pcm.byteswap()
        samples = array.array("f", (value / 32768.0 for value in pcm))
        self.tail.extend(samples)
        self.read_samples += len(samples)
        # The VAD decides speech or silence once per call, so it is fed one window at a
        # time, as the command-line recognizer does; the rest waits for the next read.
        self.unfed.extend(samples)
        fed = len(self.unfed) - len(self.unfed) % VAD_WINDOW
        if fed:
            buffer = (c_float * fed).from_buffer(self.unfed)
            for start in range(0, fed, VAD_WINDOW):
                self._vad_accept(self._vad, ctypes.cast(ctypes.byref(buffer, start * 4), c_float_p), VAD_WINDOW)
            del buffer
            del self.unfed[:fed]

    def _take_segments(self) -> None:
        while not self._vad_empty(self._vad):
            segment = self._vad_front(self._vad)
            try:
                start, count = segment.contents.start, segment.contents.n
                if count > 0:
                    self.segments.append(self.recognize(segment.contents.samples, count))
                end = start + count
                if end > self.tail_start:
                    del self.tail[:min(len(self.tail), end - self.tail_start)]
                    self.tail_start = end
            finally:
                self._free_segment(segment)
                self._vad_pop(self._vad)

    def preview(self) -> dict:
        self._read()
        self._take_segments()
        partial = ""
        if self._vad_detected(self._vad):
            # Speech that has not ended yet: recognized now, and again next time.
            count = min(len(self.tail), int(VAD_MAX_SPEECH * SAMPLE_RATE))
            if count >= MIN_PARTIAL:
                window = self.tail[len(self.tail) - count:]
                partial = self.recognize((c_float * count).from_buffer(window), count)
        elif len(self.tail) > TAIL_KEEP:
            # Silence: keep only what may be the start of the next segment.
            drop = len(self.tail) - TAIL_KEEP
            del self.tail[:drop]
            self.tail_start += drop
        return {"segments": [text for text in self.segments if text], "partial": partial}

    def finish(self) -> dict:
        self._read()
        if self.unfed:
            count = len(self.unfed)
            self._vad_accept(self._vad, (c_float * count).from_buffer(self.unfed), count)
        self._vad_flush(self._vad)
        self._take_segments()
        segments = [text for text in self.segments if text]
        self.begin(None)
        return {"segments": segments}


def _reply(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    try:
        engine = Engine(json.loads(sys.argv[1]))
    except Exception as error:  # noqa: BLE001 - reported to the plugin, which falls back to the command line
        _reply({"error": f"{type(error).__name__}: {error}"})
        return 1
    _reply({"ready": True})
    for line in sys.stdin:
        request: dict = {}
        try:
            request = json.loads(line)
            op = request.get("op")
            if op == "begin":
                engine.begin(str(request["wav"]))
            elif op == "end":
                engine.begin(None)
            elif op == "preview":
                _reply(engine.preview())
            elif op == "finish":
                _reply(engine.finish())
            else:
                _reply({"error": f"unknown request {op!r}"})
        except Exception as error:  # noqa: BLE001 - one bad request must not end the process
            if request.get("op") in ("preview", "finish"):
                _reply({"error": f"{type(error).__name__}: {error}"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
