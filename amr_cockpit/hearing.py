"""A command said instead of typed: the page records it and this machine turns it into text (docs/assistant.md).

Optional: `pip install 'amr-cockpit[voice]'` brings faster-whisper. The model ([assistant] whisper_model, "medium"
by default, about 1.5 GB) is downloaded into the data folder the first time someone speaks, and runs on the GPU if
there is one, else on the CPU, a sentence taking a second or a few. The voice never leaves this machine.
"""
from __future__ import annotations

import io
import threading
from pathlib import Path

MAX_BYTES = 4 * 1024 * 1024  # what a page may send: about a minute of compressed speech
# Whisper writes Chinese in simplified characters unless told otherwise; a line in the script asked for steers it.
PROMPTS = {"zh-TW": "以下是繁體中文的句子，請用繁體字。", "ja": "以下は日本語の文です。", "en": ""}
NO_SPEECH = 0.6  # a part that is more likely no speech at all is left out
WINDOW_S = 10.0  # overheard: the model listens through so much at least, not the 30 s it takes by itself, which is 3 times as quick
CODES = {"zh-TW": "zh", "ja": "ja", "en": "en"}


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


class Ears:
    def __init__(self, data_dir: Path, model: str = "medium"):
        self.folder, self.name = data_dir / "whisper", model
        self._model = None
        self._lock = threading.Lock()  # one at a time: a second sentence waits for the first

    def _load(self):
        if self._model is None:
            Whisper = _whisper()
            try:
                self._model = Whisper(self.name, device="auto", compute_type="auto", download_root=str(self.folder))
            except (RuntimeError, ValueError):  # no usable GPU after all
                self._model = Whisper(self.name, device="cpu", compute_type="int8", download_root=str(self.folder))
        return self._model

    def hear(self, audio: bytes, lang: str, words: str = "") -> str:
        """What was said in `audio` (any format the browser records: WebM/Opus, Ogg, MP4), as text. `words`: names to expect."""
        with self._lock:
            model = self._load()
            segments, _ = model.transcribe(samples(audio), language=CODES.get(lang), vad_filter=True,
                                           initial_prompt=PROMPTS.get(lang) or None, hotwords=words or None, beam_size=5)
            return "".join(s.text for s in segments if s.no_speech_prob <= NO_SPEECH).strip()  # out of silence it makes "thanks everyone"

    def warm(self) -> None:
        """Load the model, so that the first sentence does not wait for it."""
        with self._lock:
            self._load()

    def overhear(self, audio: bytes, lang: str, name: str) -> list[tuple[str, float]]:
        """The parts of what a listening page heard, each with how likely it is no speech at all (0 to 1). Quicker than `hear`,
        for sentences of some seconds; `name`: a word to expect. What it makes of music is often its own prompt: left out."""
        prompt = PROMPTS.get(lang, "")
        with self._lock:
            model, sound = self._load(), samples(audio)
            seconds = len(sound) / 16000
            model.frames = int(100 * min(30.0, max(WINDOW_S, seconds + 4.0)))
            try:
                segments, _ = model.transcribe(sound, language=CODES.get(lang), vad_filter=True, initial_prompt=prompt or None,
                                               hotwords=name, beam_size=5, condition_on_previous_text=False)
                return [(s.text.strip(), s.no_speech_prob) for s in segments if not prompt or s.text.strip(" ，。") not in prompt]
            finally:
                model.frames = None


def _whisper() -> type:
    from faster_whisper import WhisperModel

    class Whisper(WhisperModel):
        frames: int | None = None  # of 10 ms: how much of the 30 s it is given is listened through

        def encode(self, features):
            return super().encode(features if self.frames is None else features[..., :self.frames])
    return Whisper


def samples(audio: bytes):
    """The recording as 16 kHz mono float samples, what Whisper takes (decoded here: faster-whisper's own decoder
    asks PyAV for an option the version aiortc wants no longer has)."""
    import av
    import numpy as np

    out = []
    resample = av.AudioResampler(format="s16", layout="mono", rate=16000)
    with av.open(io.BytesIO(audio)) as box:
        for frame in box.decode(audio=0):
            out += [f.to_ndarray().reshape(-1) for f in resample.resample(frame)]
        out += [f.to_ndarray().reshape(-1) for f in resample.resample(None)]  # what it still holds
    return (np.concatenate(out) if out else np.zeros(0, np.int16)).astype(np.float32) / 32768.0
