"""Bloco B: corte preciso com FFmpeg + reframe vertical 9:16 + legenda queimada."""
from __future__ import annotations

from pathlib import Path

from .util import ensure_dir, ffmpeg, log, media_duration, run, slugify

TARGET_W, TARGET_H = 1080, 1920


def vertical_filter(mode: str = "blur") -> str:
    """9:16 a partir de fonte 16:9.

    blur: video inteiro centralizado sobre fundo desfocado (nao perde cena)
    crop: recorte central cheio (perde laterais, enquadra melhor o jogador)
    """
    if mode == "crop":
        # increase garante que a imagem COBRE 1080x1920 antes do recorte,
        # senao fontes 16:9 geram altura < 1920 e o crop falha.
        return (f"scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=increase"
                f":flags=bicubic,crop={TARGET_W}:{TARGET_H}")
    return (
        f"split=2[bg][fg];"
        f"[bg]scale={TARGET_W}:{TARGET_H}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_W}:{TARGET_H},gblur=sigma=24[bgb];"
        f"[fg]scale={TARGET_W}:-2:flags=bicubic[fgs];"
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2"
    )


def _subs_filter(subs: Path, font_size: int, margin_v: int = 260) -> str:
    """Filtro de legenda.

    Para .ass o estilo ja vem do arquivo (com PlayRes correto) e force_style
    NAO e aplicado - senao sobrescreve FontSize/MarginV e a legenda sai minuscula.
    """
    path = str(subs).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")
    if subs.suffix.lower() == ".ass":
        return f"subtitles=filename='{path}'"
    style = (f"FontSize={font_size},Outline=2,Shadow=0,BorderStyle=1,"
             f"PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
             f"Alignment=2,MarginV={margin_v}")
    return f"subtitles=filename='{path}':force_style='{style}'"


def cut(
    src: Path,
    start: float,
    end: float,
    dest: Path,
    cfg: dict,
    *,
    srt: Path | None = None,
) -> Path:
    """Recorta [start, end] reencodando (precisao de frame, nao de keyframe)."""
    c = cfg.get("cut", {})
    duration = max(0.1, float(end) - float(start))
    ensure_dir(dest.parent)

    chain: list[str] = []
    if c.get("vertical"):
        chain.append(vertical_filter(str(c.get("vertical_mode", "blur"))))
    if srt is not None and c.get("burn_subs") and Path(srt).is_file():
        chain.append(_subs_filter(Path(srt), int(c.get("font_size", 64)),
                                  int(c.get("margin_v", 260))))
    if c.get("fps"):
        chain.append(f"fps={int(c['fps'])}")

    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
           "-ss", f"{float(start):.3f}", "-i", str(src), "-t", f"{duration:.3f}"]
    if chain:
        # saida sempre rotulada e mapeada: nao depende de auto-map do ffmpeg
        cmd += ["-filter_complex", ";".join(_link(chain)), "-map", "[vout]"]
    else:
        cmd += ["-map", "0:v:0"]
    cmd += [
        "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", str(c.get("preset", "veryfast")),
        "-crf", str(c.get("crf", 20)), "-pix_fmt", "yuv420p",
        "-profile:v", "high", "-level", "4.1",
        "-c:a", "aac", "-b:a", str(c.get("audio_bitrate", "128k")), "-ar", "44100",
        "-movflags", "+faststart",
        str(dest),
    ]
    run(cmd)
    if not dest.is_file() or dest.stat().st_size < 1024:
        raise RuntimeError(f"corte vazio ou invalido: {dest}")
    log(f"corte gerado: {dest.name} "
        f"({dest.stat().st_size / 1e6:.1f} MB, {media_duration(dest):.1f}s)")
    return dest


def _link(chain: list[str]) -> list[str]:
    """Encadeia filtros em filter_complex rotulando entradas e saidas.

    Necessario porque o filtro vertical 'blur' ja contem labels internos
    ([bg]/[fg]) e nao pode ser concatenado por virgula.
    """
    parts: list[str] = []
    cur_in = "[0:v]"
    for i, f in enumerate(chain):
        out = "[vout]" if i == len(chain) - 1 else f"[v{i}]"
        parts.append(f"{cur_in}{f}{out}")
        cur_in = out
    return parts


def clip_name(index: int, title: str, score: float | None = None) -> str:
    tag = f"-s{int(round((score or 0) * 10)):03d}" if score is not None else ""
    return f"{index:02d}-{slugify(title, maxlen=48)}{tag}.mp4"


def probe_report(path: Path) -> dict:
    """Verificacao pos-corte: resolucao, duracao, presenca de audio."""
    from .util import ffprobe
    proc = run([ffprobe(), "-v", "error", "-show_entries",
                "stream=codec_type,width,height,codec_name:format=duration,size",
                "-of", "json", str(path)], quiet=True)
    import json
    data = json.loads(proc.stdout or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    return {
        "width": video.get("width"), "height": video.get("height"),
        "vcodec": video.get("codec_name"), "acodec": audio.get("codec_name"),
        "duration": round(float(data.get("format", {}).get("duration", 0) or 0), 2),
        "size_mb": round(int(data.get("format", {}).get("size", 0) or 0) / 1e6, 2),
    }
