"""Helper process for wordtimes.py: lines words up with the moment they are said, with WhisperMLX's aligner.
Runs with data/captions/timing's Python, never ClipForge's own, and ends when it is done, so its memory is given back.

  wordtimes_worker.py download            fetch the listening model into $HF_HOME
  wordtimes_worker.py align <job.json>    {"wav": path, "segments": [{"start", "end", "words": [..]}]} (seconds in the wav)
                                          -> one JSON line on stdout: {"segments": [[[start, end, score] or null per word]]}
"""
import json
import sys
import wave

MODEL = "facebook/wav2vec2-base-960h"       # small, English, runs in a second or two on the processor


class _WholeSegments:
    """WhisperMLX splits each piece into sentences with a language file it downloads. The pieces sent here are already
    short, so that file isn't needed."""

    def span_tokenize(self, text):
        return [(0, len(text))]


def read_wav(path):
    import numpy as np
    with wave.open(path, "rb") as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1:
            raise ValueError("expected 16 kHz mono sound")
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def download():
    from huggingface_hub import hf_hub_download
    for f in ("config.json", "preprocessor_config.json", "tokenizer_config.json", "special_tokens_map.json", "vocab.json",
              "model.safetensors"):
        hf_hub_download(MODEL, f)


def align(job):
    from whispermlx import alignment
    alignment.nltk_load = lambda *_a, **_k: _WholeSegments()
    model, meta = alignment.load_align_model("en", "cpu", model_name=MODEL, model_cache_only=True)
    audio = read_wav(job["wav"])
    out = []
    for seg in job["segments"]:
        words = seg["words"]
        got = [None] * len(words)
        try:
            r = alignment.align([{"start": seg["start"], "end": seg["end"], "text": " ".join(words)}], model, meta, audio, "cpu")
            found = r["word_segments"]
            if [f["word"] for f in found] == words:       # anything else can't be matched back to the words
                got = [[f["start"], f["end"], f.get("score", 0.0)] if f.get("start") is not None and f.get("end") is not None
                       else None for f in found]
        except Exception as e:
            print(f"piece skipped: {type(e).__name__}: {e}", file=sys.stderr)
        out.append(got)
    return {"segments": out}


if __name__ == "__main__":
    if sys.argv[1:2] == ["download"]:
        download()
    elif sys.argv[1:2] == ["align"] and len(sys.argv) == 3:
        with open(sys.argv[2], encoding="utf-8") as f:
            job = json.load(f)
        out, sys.stdout = sys.stdout, sys.stderr          # libraries that print must not get into the answer
        out.write(json.dumps(align(job)) + "\n")
    else:
        sys.exit(__doc__)
