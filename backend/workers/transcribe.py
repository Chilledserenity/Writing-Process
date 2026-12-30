"""Local speech-to-text adapters. Optional: nothing here is imported unless the user has
installed faster-whisper and a model is present locally. No cloud transcription exists.

STATUS (see docs/PROGRESS.md): the faster-whisper path could not be executed in the build
environment (model weights unreachable) and is NOT RUN. The mock adapter is for tests only.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .alignment import HypWord
from backend.app.textnorm import match_forms, norm_token

_model_cache: dict[str, object] = {}


class TranscriberUnavailable(RuntimeError):
    pass


def _load(model_name: str):
    try:
        from faster_whisper import WhisperModel   # type: ignore
    except ImportError:
        raise TranscriberUnavailable(
            "Local speech recognition is not installed. Install it with "
            "'pip install -r requirements-asr.txt' (see README), or supply a timed transcript.") from None
    if model_name not in _model_cache:
        # CPU int8 by default; CUDA is opt-in via ISRE_WHISPER_DEVICE. Weights download only on this explicit use.
        import os
        device = os.environ.get("ISRE_WHISPER_DEVICE", "cpu")
        _model_cache[model_name] = WhisperModel(model_name, device=device,
                                                compute_type="int8" if device == "cpu" else "float16")
    return _model_cache[model_name]


def asr_words(audio: Path, language: str | None, cancelled: Callable[[], bool],
              model_name: str | None = None) -> tuple[list[HypWord], str]:
    """Transcribe the actual recording with word timestamps (ALN-02)."""
    import os
    model = _load(model_name or os.environ.get("ISRE_WHISPER_MODEL", "base.en"))
    segments, _ = model.transcribe(str(audio), language=(language or "en")[:2], word_timestamps=True, vad_filter=True)
    out: list[HypWord] = []
    for si, seg in enumerate(segments):
        if cancelled():
            break
        first = True
        for w in seg.words or []:
            for f in match_forms(norm_token(w.word)):
                out.append(HypWord(f, round(w.start * 1000), round(w.end * 1000), si, first, True, w.word.strip()))
                first = False
    return out, "word"


class Transcriber:
    """Dictation / push-to-talk transcription. Transcription only: no generation, no clean-up."""
    name = "none"
    available = False

    def transcribe(self, data: bytes, suffix: str = ".webm") -> str:
        raise TranscriberUnavailable("No local dictation engine is configured. Typed input is available.")


class FasterWhisperTranscriber(Transcriber):
    name = "faster_whisper"

    def __init__(self, model_name: str):
        self.model_name = model_name
        try:
            import faster_whisper  # noqa: F401
            self.available = True
        except ImportError:
            self.available = False

    def transcribe(self, data: bytes, suffix: str = ".webm") -> str:
        import tempfile
        model = _load(self.model_name)
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(data)
            tmp = f.name
        try:
            segments, _ = model.transcribe(tmp, vad_filter=True)
            return " ".join(s.text.strip() for s in segments).strip()
        finally:
            Path(tmp).unlink(missing_ok=True)   # audio is not retained unless the user opts in elsewhere


class MockTranscriber(Transcriber):
    """TEST ONLY. Returns a fixed, clearly artificial transcript regardless of the audio."""
    name = "mock"
    available = True

    def __init__(self, text: str = "mock dictation transcript with a deliberate eror"):
        self.text = text

    def transcribe(self, data: bytes, suffix: str = ".webm") -> str:
        return self.text


def make_transcriber(kind: str, model_name: str) -> Transcriber:
    import os
    if kind == "mock":
        return MockTranscriber(os.environ.get("ISRE_MOCK_TRANSCRIPT", MockTranscriber().text))
    if kind == "faster_whisper":
        return FasterWhisperTranscriber(model_name)
    return Transcriber()
