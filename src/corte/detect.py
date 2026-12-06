"""Bloco B1: deteccao de highlights sem IA paga.

Sinais combinados:
  1. loudness (RMS por frame de 0.1 s via ffmpeg astats) -> grito/hype/chat de voz
  2. palavras-chave na transcricao ("clipa isso", "nao acredito", ...)
  3. taxa de fala (palavras/s) -> narracao acelerada

Saida: candidatos ordenados por score, com supressao de vizinhos (NMS).
"""
from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path

from .util import ffmpeg, log, media_duration, run

RMS_RE = re.compile(r"lavfi\.astats\.Overall\.RMS_level=(-?inf|-?\d+(?:\.\d+)?)", re.I)
FLOOR_DB = -91.0  # piso quando o frame e silencio absoluto (-inf)


# ---------------------------------------------------------------- loudness

def loudness_series(src: Path, *, hop: float = 0.1) -> list[float]:
    """RMS em dB por frame de `hop` segundos. Lista vazia se nao houver audio."""
    rate = 16000
    nsamples = max(160, int(round(rate * hop)))
    proc = run(
        [ffmpeg(), "-hide_banner", "-nostats", "-loglevel", "info", "-i", str(src),
         "-map", "0:a:0", "-af",
         f"aresample={rate},aformat=channel_layouts=mono,asetnsamples=n={nsamples}:p=0,"
         f"astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
         "-f", "null", "-"],
        capture=True, check=False,
    )
    blob = (proc.stdout or "") + "\n" + (proc.stderr or "")
    series: list[float] = []
    for match in RMS_RE.finditer(blob):
        raw = match.group(1).lower()
        series.append(FLOOR_DB if "inf" in raw else float(raw))
    if not series:
        log("nenhum frame de audio medido (video mudo?)", level="AVISO")
    return series


def moving_average(series: list[float], window_frames: int) -> list[float]:
    """Media movel centrada com soma acumulada - O(n)."""
    n = len(series)
    if n == 0 or window_frames <= 1:
        return list(series)
    half = window_frames // 2
    prefix = [0.0] * (n + 1)
    for i, v in enumerate(series):
        prefix[i + 1] = prefix[i] + v
    out = []
    for i in range(n):
        a = max(0, i - half)
        b = min(n, i + half + 1)
        out.append((prefix[b] - prefix[a]) / (b - a))
    return out


def _robust_scale(values: list[float]) -> tuple[float, float]:
    """(centro, escala) via mediana e MAD - imune a picos isolados."""
    if not values:
        return 0.0, 1.0
    ordered = sorted(values)
    n = len(ordered)
    median = ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2
    devs = sorted(abs(v - median) for v in values)
    mad = devs[n // 2] if n % 2 else (devs[n // 2 - 1] + devs[n // 2]) / 2
    scale = mad * 1.4826
    if scale < 0.5:  # audio muito comprimido/normalizado
        lo, hi = ordered[int(0.1 * (n - 1))], ordered[int(0.9 * (n - 1))]
        scale = max((hi - lo) / 2.56, 0.5)
    return median, scale


# ---------------------------------------------------------------- palavras-chave

def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower()).strip()


def build_keyword_matcher(keywords: list[str]):
    norm = [_norm(k) for k in keywords if _norm(k)]
    if not norm:
        return lambda _text: 0
    pats = []
    for k in norm:
        if re.fullmatch(r"(k{3,}|(ha){2,}h?)", k):   # risada: casa repeticoes
            pats.append(re.escape(k[:3]) + r"+")
        elif " " in k:
            pats.append(r"\b" + re.escape(k) + r"\b")
        else:
            pats.append(r"\b" + re.escape(k) + r"\w{0,3}\b")
    rx = re.compile("|".join(pats))

    def count(text: str) -> int:
        return len(rx.findall(_norm(text)))

    return count


# ---------------------------------------------------------------- score / NMS

def score_frames(series: list[float], segments: list[dict], cfg: dict) -> list[float]:
    d = cfg["detect"]
    hop = float(d["hop"])
    smooth = moving_average(series, max(1, int(round(float(d["smooth_window"]) / hop))))
    center, scale = _robust_scale(smooth)
    loud = [max(0.0, (v - center) / scale) for v in smooth]

    n = len(series)
    kw = [0.0] * n
    rate = [0.0] * n
    if segments:
        count = build_keyword_matcher(d.get("keywords", []))
        rates: list[tuple[int, int, float]] = []
        for seg in segments:
            i0 = max(0, int(float(seg["start"]) / hop))
            i1 = min(n, int(math.ceil(float(seg["end"]) / hop)))
            if i1 <= i0:
                continue
            hits = count(seg.get("text", ""))
            if hits:
                bonus = min(3.0, 1.0 + 0.5 * (hits - 1))
                for i in range(i0, i1):
                    kw[i] = max(kw[i], bonus)
            dur = max(0.4, float(seg["end"]) - float(seg["start"]))
            rates.append((i0, i1, len(str(seg.get("text", "")).split()) / dur))
        if rates:
            center_r, scale_r = _robust_scale([r for _, _, r in rates])
            for i0, i1, r in rates:
                z = max(0.0, (r - center_r) / scale_r)
                for i in range(i0, i1):
                    rate[i] = max(rate[i], min(3.0, z))

    wl, wk, wr = float(d["weight_loudness"]), float(d["weight_keyword"]), float(d["weight_rate"])
    return [wl * loud[i] + wk * kw[i] + wr * rate[i] for i in range(n)]


def _snap_start(t: float, segments: list[dict], tolerance: float = 4.0) -> float:
    """Alinha o inicio ao comeco de uma fala proxima (evita cortar no meio da frase)."""
    best = t
    best_delta = tolerance
    for seg in segments:
        s = float(seg["start"])
        delta = abs(s - t)
        if delta < best_delta:
            best, best_delta = s, delta
    return max(0.0, best)


def find_candidates(
    src: Path,
    segments: list[dict],
    cfg: dict,
    *,
    limit: int = 3,
    duration: float | None = None,
) -> list[dict]:
    d = cfg["detect"]
    hop = float(d["hop"])
    total = float(duration if duration is not None else media_duration(src))
    series = loudness_series(src, hop=hop)
    if not series:
        return []
    if total <= 0:
        total = len(series) * hop

    scores = score_frames(series, segments, cfg)
    head = float(d["skip_head"]) if total > 4 * float(d["skip_head"]) else 0.0
    tail = float(d["skip_tail"]) if total > 4 * float(d["skip_tail"]) else 0.0
    i_lo, i_hi = int(head / hop), max(1, int((total - tail) / hop))

    order = sorted(
        (i for i in range(min(len(scores), i_hi)) if i >= i_lo),
        key=lambda i: scores[i],
        reverse=True,
    )

    pre, post = float(d["clip_pre"]), float(d["clip_post"])
    min_dur, max_dur = float(d["min_duration"]), float(d["max_duration"])
    min_gap = float(d["min_gap"])
    min_score = float(d.get("min_score", 0.0))

    picked: list[dict] = []
    rejected = 0
    for i in order:
        if len(picked) >= limit:
            break
        if scores[i] < min_score:
            rejected += 1
            continue
        peak = i * hop
        if any(abs(peak - c["peak"]) < min_gap for c in picked):
            continue
        start = max(0.0, peak - pre)
        if d.get("snap_to_speech") and segments:
            start = _snap_start(start, segments)
        end = min(total, max(start + min_dur, peak + post))
        if end - start > max_dur:
            end = start + max_dur
        if end - start < min_dur:
            continue
        if any(start < c["end"] and end > c["start"] for c in picked):
            continue
        text = " ".join(
            str(s.get("text", "")).strip() for s in segments
            if float(s["end"]) > start and float(s["start"]) < end
        ).strip()
        picked.append({
            "peak": round(peak, 2),
            "start": round(start, 2),
            "end": round(end, 2),
            "duration": round(end - start, 2),
            "score": round(scores[i], 3),
            "text": text[:400],
        })

    if rejected:
        log(f"{rejected} trechos abaixo de min_score={min_score} descartados")
    if not picked:
        log("nenhum highlight acima do limiar. Reduza detect.min_score ou ative ASR",
            level="AVISO")
    picked.sort(key=lambda c: -c["score"])
    for rank, c in enumerate(picked, 1):
        c["rank"] = rank
        log(f"candidato #{rank}: {c['start']:.1f}s -> {c['end']:.1f}s "
            f"({c['duration']:.1f}s) score={c['score']}")
    return picked
