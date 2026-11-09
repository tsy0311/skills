"""Transcribe new Douyin videos in the inbox so Douyin Intel can analyze them.

Usage:  python tools/douyin_transcribe.py [inbox ...]
        (default inboxes: <OneDrive>/Douyin Inbox  and
         (OneDrive is ~/OneDrive on Windows, ~/Library/CloudStorage/OneDrive-* on macOS)
         ~/WorkBuddy AI/2026-10-30-16-55-31/douyin-inbox)

For every audio/video file that has no matching caption yet, writes next to it:
  <base>.srt   timestamped subtitles
  <base>.txt   plain transcript
  <base>.meta.json  language, duration, model, device
Files that already have a .srt, .vtt or .txt with the same base name are skipped,
so a creator's own captions always win and nothing is transcribed twice.

Runs locally with faster-whisper (GPU if available, otherwise CPU). Nothing is
uploaded anywhere. Prints one JSON line per file and a final summary line.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()


def onedrive_root():
    """OneDrive's local folder: ~/OneDrive on Windows; ~/Library/CloudStorage/OneDrive-* on macOS."""
    if sys.platform == "darwin":
        clouds = sorted((HOME / "Library" / "CloudStorage").glob("OneDrive*"))
        if clouds:
            return clouds[0]
    return HOME / "OneDrive"


DEFAULT_INBOXES = [onedrive_root() / "Douyin Inbox",
                   HOME / "WorkBuddy AI" / "2026-10-30-16-55-31" / "douyin-inbox"]
MEDIA = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".m4a", ".mp3", ".wav", ".aac", ".flac"}
CAPTIONS = (".srt", ".vtt", ".txt")
MODEL = "medium"


def stamp(t):
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}".replace(".", ",")


def load_model():
    from faster_whisper import WhisperModel
    if sys.platform == "darwin":  # no CUDA on a Mac; int8 on CPU runs well on Apple silicon
        return WhisperModel(MODEL, device="cpu", compute_type="int8"), "cpu"
    try:
        model = WhisperModel(MODEL, device="cuda", compute_type="float16")
        return model, "cuda"
    except Exception:
        return WhisperModel(MODEL, device="cpu", compute_type="int8"), "cpu"


def pending(inboxes):
    for inbox in inboxes:
        if not inbox.is_dir():
            continue
        for p in sorted(inbox.rglob("*")):
            if p.suffix.lower() in MEDIA and p.is_file():
                if not any(p.with_suffix(ext).exists() for ext in CAPTIONS):
                    yield p


def decode(path):
    """16 kHz mono float32 audio via ffmpeg (avoids PyAV version breakage)."""
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def transcribe(model, device, path):
    t0 = time.time()
    audio = decode(path)
    try:
        segments, info = model.transcribe(audio, vad_filter=True, beam_size=5)
        segments = list(segments)
    except RuntimeError as e:
        if device == "cuda":  # missing CUDA runtime DLLs show up here, retry on CPU
            from faster_whisper import WhisperModel
            model, device = WhisperModel(MODEL, device="cpu", compute_type="int8"), "cpu"
            segments, info = model.transcribe(audio, vad_filter=True, beam_size=5)
            segments = list(segments)
        else:
            raise e
    srt = "\n".join(f"{i}\n{stamp(s.start)} --> {stamp(s.end)}\n{s.text.strip()}\n"
                    for i, s in enumerate(segments, 1))
    path.with_suffix(".srt").write_text(srt, encoding="utf-8")
    path.with_suffix(".txt").write_text("\n".join(s.text.strip() for s in segments), encoding="utf-8")
    meta = {"file": path.name, "language": info.language, "language_probability": round(info.language_probability, 3),
            "duration_s": round(info.duration, 1), "segments": len(segments), "model": MODEL, "device": device,
            "seconds": round(time.time() - t0, 1), "transcribed_at": time.strftime("%Y-%m-%d %H:%M")}
    path.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta, model, device


def main():
    inboxes = [Path(a) for a in sys.argv[1:]] or DEFAULT_INBOXES
    for inbox in inboxes:
        if inbox == DEFAULT_INBOXES[0]:
            inbox.mkdir(parents=True, exist_ok=True)
    todo = list(pending(inboxes))
    done = failed = 0
    if todo:
        model, device = load_model()
        for p in todo:
            try:
                meta, model, device = transcribe(model, device, p)
                print(json.dumps({"ok": True, "path": str(p), **meta}, ensure_ascii=False))
                done += 1
            except Exception as e:  # keep going; report the failure
                print(json.dumps({"ok": False, "path": str(p), "error": str(e)[:300]}, ensure_ascii=False))
                failed += 1
    print(json.dumps({"summary": True, "transcribed": done, "failed": failed,
                      "inboxes": [str(i) for i in inboxes if i.is_dir()]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
