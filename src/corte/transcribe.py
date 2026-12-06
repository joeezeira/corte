"""ASR gratuito. Backends: none | whispercpp | faster-whisper | groq.

Saida unica: lista de segmentos [{"start": s, "end": s, "text": str}].
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .util import (chunks, ensure_dir, ffmpeg, log, media_duration, read_json,
                   require_tool, run, write_json)

GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"


# ---------------------------------------------------------------- audio

def extract_wav(src: Path, dest: Path, *, rate: int = 16000) -> Path:
    """WAV 16 kHz mono - formato que todo backend de ASR aceita."""
    if dest.is_file() and dest.stat().st_size > 1024:
        return dest
    ensure_dir(dest.parent)
    run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-vn", "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(dest)])
    return dest


def _compress_slice(src: Path, dest: Path, start: float, dur: float) -> Path:
    """Fatia em OGG/Opus 16 kbps - cabe no limite de 25 MB de APIs gratuitas."""
    run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
         "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src),
         "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libopus", "-b:a", "16k",
         str(dest)])
    return dest


# ---------------------------------------------------------------- backends

def _whispercpp(wav: Path, cfg: dict, workdir: Path) -> list[dict]:
    asr = cfg["asr"]
    binary = asr.get("whispercpp_bin") or os.environ.get("WHISPER_CPP_BIN")
    model = asr.get("whispercpp_model") or os.environ.get("WHISPER_CPP_MODEL")
    if not binary or not model:
        raise RuntimeError(
            "defina whispercpp_bin/whispercpp_model (ou WHISPER_CPP_BIN/WHISPER_CPP_MODEL). "
            "Use scripts/setup_termux.sh --whisper"
        )
    if not Path(binary).exists():
        require_tool(str(binary), "compile whisper.cpp primeiro")
    prefix = workdir / "asr_whispercpp"
    run([str(binary), "-m", str(model), "-f", str(wav), "-l", asr.get("language", "pt"),
         "-oj", "-of", str(prefix), "-np", "-nt"])
    data = read_json(prefix.with_suffix(".json"), {}) or {}
    segs = []
    for item in data.get("transcription", []):
        off = item.get("offsets") or {}
        segs.append({
            "start": float(off.get("from", 0)) / 1000.0,
            "end": float(off.get("to", 0)) / 1000.0,
            "text": (item.get("text") or "").strip(),
        })
    return segs


def _faster_whisper(wav: Path, cfg: dict) -> list[dict]:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("pip install faster-whisper (ou use backend whispercpp)") from exc
    asr = cfg["asr"]
    model = WhisperModel(asr.get("model", "base"), device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        str(wav), language=asr.get("language", "pt"), vad_filter=True,
    )
    return [{"start": float(s.start), "end": float(s.end), "text": (s.text or "").strip()}
            for s in segments]


def _groq(src: Path, cfg: dict, workdir: Path) -> list[dict]:
    """Free tier da Groq (whisper-large-v3-turbo). Requer GROQ_API_KEY."""
    import requests  # import tardio: so quem usa groq paga o custo

    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY ausente no ambiente/.env")
    asr = cfg["asr"]
    model = asr.get("model") or "whisper-large-v3-turbo"
    if model in {"base", "tiny", "small"}:  # nomes locais nao existem na API
        model = "whisper-large-v3-turbo"
    chunk = float(asr.get("chunk_seconds", 540))
    total = media_duration(src)
    segs: list[dict] = []
    idx = 0
    start = 0.0
    while start < total:
        dur = min(chunk, total - start)
        part = _compress_slice(src, workdir / f"asr_part_{idx:03d}.ogg", start, dur)
        with part.open("rb") as fh:
            resp = requests.post(
                GROQ_URL,
                headers={"Authorization": f"Bearer {key}"},
                files={"file": (part.name, fh, "audio/ogg")},
                data={"model": model, "language": asr.get("language", "pt"),
                      "response_format": "verbose_json"},
                timeout=600,
            )
        if resp.status_code != 200:
            raise RuntimeError(f"groq HTTP {resp.status_code}: {resp.text[:300]}")
        for s in resp.json().get("segments", []):
            segs.append({
                "start": float(s.get("start", 0)) + start,
                "end": float(s.get("end", 0)) + start,
                "text": (s.get("text") or "").strip(),
            })
        part.unlink(missing_ok=True)
        start += dur
        idx += 1
    return segs


# ---------------------------------------------------------------- api publica

def transcribe(src: Path, workdir: Path, cfg: dict, *, force: bool = False) -> list[dict]:
    backend = (cfg.get("asr", {}).get("backend") or "none").lower()
    cache = workdir / "transcript.json"
    if cache.is_file() and not force:
        cached = read_json(cache, {}) or {}
        if cached.get("backend") == backend:
            log(f"transcricao em cache: {len(cached.get('segments', []))} segmentos")
            return cached.get("segments", [])

    if backend in {"none", "off", "false"}:
        log("ASR desligado (backend=none): deteccao usara somente audio")
        segs: list[dict] = []
    elif backend == "groq":
        segs = _groq(src, cfg, ensure_dir(workdir))
    else:
        wav = extract_wav(src, workdir / "audio16k.wav")
        if backend == "whispercpp":
            segs = _whispercpp(wav, cfg, ensure_dir(workdir))
        elif backend in {"faster-whisper", "faster_whisper", "fasterwhisper"}:
            segs = _faster_whisper(wav, cfg)
        else:
            raise ValueError(f"backend de ASR desconhecido: {backend}")

    segs = [s for s in segs if s.get("end", 0) > s.get("start", 0) and s.get("text")]
    segs.sort(key=lambda s: s["start"])
    write_json(cache, {"backend": backend, "segments": segs})
    log(f"transcricao: {len(segs)} segmentos ({backend})")
    return segs


def to_srt(segments: list[dict], *, offset: float = 0.0, window: tuple[float, float] | None = None,
           max_chars: int = 38) -> str:
    """Gera SRT (opcionalmente recortado para uma janela e rebaseado em 0)."""
    from .util import fmt_tc

    out: list[str] = []
    idx = 1
    for seg in segments:
        s, e = float(seg["start"]), float(seg["end"])
        if window:
            w0, w1 = window
            if e <= w0 or s >= w1:
                continue
            s, e = max(s, w0), min(e, w1)
        s, e = s - offset, e - offset
        if e <= s:
            continue
        text = " ".join(str(seg.get("text", "")).split())
        if not text:
            continue
        lines, cur = [], ""
        for word in text.split():
            if len(cur) + len(word) + 1 > max_chars and cur:
                lines.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}".strip()
        if cur:
            lines.append(cur)
        body = "\n".join(lines[:2]) if len(lines) <= 2 else "\n".join(
            [" ".join(lines[: len(lines) // 2]), " ".join(lines[len(lines) // 2:])]
        )
        out.append(f"{idx}\n{fmt_tc(s, comma=True)} --> {fmt_tc(e, comma=True)}\n{body}\n")
        idx += 1
    return "\n".join(out)


def to_ass(
    segments: list[dict],
    *,
    offset: float = 0.0,
    window: tuple[float, float] | None = None,
    play_res: tuple[int, int] = (1080, 1920),
    font_size: int = 64,
    margin_v: int = 260,
    font_name: str = "DejaVu Sans",
    max_chars: int = 26,
) -> str:
    """ASS com PlayRes explicito.

    Necessario porque SRT convertido pelo ffmpeg assume PlayRes 384x288 e o
    libass multiplica FontSize/MarginV pela razao de escala, jogando a legenda
    para o meio do quadro. Com PlayRes real os valores ficam em pixels.
    """
    from .util import fmt_tc

    w, h = play_res
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {w}\nPlayResY: {h}\n"
        "WrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Corte,{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,"
        f"&H64000000,-1,0,0,0,100,100,0,0,1,{max(2, font_size // 14)},2,2,60,60,"
        f"{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    def ass_tc(value: float) -> str:
        base = fmt_tc(max(0.0, value))           # HH:MM:SS.mmm
        hh, mm, rest = base.split(":")
        return f"{int(hh)}:{mm}:{rest[:-1]}"      # ASS usa centesimos

    rows: list[str] = []
    for seg in segments:
        s, e = float(seg["start"]), float(seg["end"])
        if window:
            w0, w1 = window
            if e <= w0 or s >= w1:
                continue
            s, e = max(s, w0), min(e, w1)
        s, e = s - offset, e - offset
        if e <= s:
            continue
        text = " ".join(str(seg.get("text", "")).split())
        if not text:
            continue
        lines, cur = [], ""
        for word in text.split():
            if len(cur) + len(word) + 1 > max_chars and cur:
                lines.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}".strip()
        if cur:
            lines.append(cur)
        body = "\\N".join(lines[:3]).replace("{", "(").replace("}", ")")
        rows.append(f"Dialogue: 0,{ass_tc(s)},{ass_tc(e)},Corte,,0,0,0,,{body}")
    return header + "\n".join(rows) + "\n"
