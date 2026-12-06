"""Bloco A: obtencao do VOD com yt-dlp (Twitch/YouTube/Kick)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

from .util import ensure_dir, fmt_tc, log, parse_tc, require_tool, run

# Allowlist: impede que a URL do usuario aponte para host arbitrario (SSRF / abuso).
ALLOWED_HOSTS = {
    "twitch.tv", "www.twitch.tv", "m.twitch.tv", "clips.twitch.tv",
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "kick.com", "www.kick.com",
}


class UrlRejected(ValueError):
    pass


def ytdlp() -> str:
    return require_tool("yt-dlp", "Termux: pip install -U yt-dlp")


def validate_url(url: str) -> str:
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise UrlRejected("URL deve comecar com http:// ou https://")
    host = (urlparse(url).hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise UrlRejected(
            f"host nao permitido: {host!r}. Permitidos: {', '.join(sorted(ALLOWED_HOSTS))}"
        )
    return url


def _auth_args(dl_cfg: dict) -> list[str]:
    args: list[str] = []
    if dl_cfg.get("cookies_from_browser"):
        args += ["--cookies-from-browser", str(dl_cfg["cookies_from_browser"])]
    if dl_cfg.get("cookies_file"):
        args += ["--cookies", str(dl_cfg["cookies_file"])]
    return args


CHANNEL_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_]{2,24}$")


def validate_channel(name: str) -> str:
    """Aceita so login valido de canal: impede injecao de path/host na URL."""
    name = (name or "").strip().lstrip("@").lower()
    if not CHANNEL_RE.match(name):
        raise UrlRejected(f"nome de canal invalido: {name!r}")
    return name


def latest_vod(channel: str, cfg: dict, *, platform: str = "twitch") -> dict:
    """VOD de live mais recente de um canal (sem API paga).

    Usa `filter=archives` para pegar SOMENTE transmissoes arquivadas: a aba
    padrao /videos mistura highlights e uploads, e um highlight viral antigo
    venceria qualquer live recente numa ordenacao por views.

    `view_count` NAO e horas assistidas - e a metrica gratuita mensuravel.
    """
    import time as _time

    login = validate_channel(channel)
    base = {
        "twitch": "https://www.twitch.tv/{}/videos?filter=archives&sort=time",
        "youtube": "https://www.youtube.com/@{}/streams",
    }[platform]
    url = base.format(login)
    proc = run(
        [ytdlp(), "--no-warnings", "--skip-download", "--playlist-items", "1", "-J",
         *_auth_args(cfg.get("download", {})), url],
        capture=True, check=False,
    )
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return {"channel": login, "ok": False,
                "error": ((proc.stderr or "sem saida").strip().splitlines() or ["?"])[-1][:200]}
    data = json.loads(proc.stdout)
    if data.get("_type") == "playlist":
        entries = [e for e in (data.get("entries") or []) if e]
        if not entries:
            # sem esta guarda o proprio objeto da playlist viraria "o VOD"
            return {"channel": login, "ok": False,
                    "error": "nenhuma transmissao arquivada publica"}
        entry = entries[0]
    else:
        entry = data

    duration = float(entry.get("duration") or 0.0)
    ts = int(entry.get("timestamp") or 0)
    age_h = (_time.time() - ts) / 3600.0 if ts else float("inf")
    return {
        "channel": login,
        "ok": True,
        "vod_id": str(entry.get("id") or ""),
        "title": entry.get("title") or "",
        "view_count": int(entry.get("view_count") or 0),
        "duration": duration,
        "age_hours": round(age_h, 1) if age_h != float("inf") else None,
        "upload_date": entry.get("upload_date") or "",
        "timestamp": ts,
        "url": entry.get("webpage_url") or url,
    }


def rank_channels(
    channels: list[str],
    cfg: dict,
    *,
    platform: str = "twitch",
    max_age_hours: float = 24.0,
    min_duration: float = 1800.0,
) -> list[dict]:
    """Ordena canais por audiencia entre VODs recentes e utilizaveis.

    Descarta VOD fora da janela de `max_age_hours` e mais curto que
    `min_duration` (padrao 30 min): um clipe curto nao serve para cortar,
    e um highlight antigo nao representa audiencia das ultimas 24h.
    """
    out: list[dict] = []
    for name in channels:
        try:
            out.append(latest_vod(name, cfg, platform=platform))
        except UrlRejected as exc:
            out.append({"channel": name, "ok": False, "error": str(exc)})

    for r in out:
        if not r.get("ok"):
            continue
        age = r.get("age_hours")
        if age is None or age > max_age_hours:
            r["eligible"] = False
            r["reason"] = f"VOD tem {age if age is not None else '?'}h (janela {max_age_hours}h)"
        elif r.get("duration", 0) < min_duration:
            r["eligible"] = False
            r["reason"] = (f"VOD de {r['duration'] / 60:.1f} min "
                           f"(minimo {min_duration / 60:.0f} min)")
        else:
            r["eligible"] = True
            r["reason"] = ""

    elig = sorted([r for r in out if r.get("eligible")],
                  key=lambda r: (-r["view_count"], -(r.get("timestamp") or 0)))
    for i, r in enumerate(elig, 1):
        r["rank"] = i
    rest = [r for r in out if not r.get("eligible")]
    rest.sort(key=lambda r: -(r.get("timestamp") or 0))
    return elig + rest


def probe(url: str, cfg: dict) -> dict:
    """Metadados sem baixar midia: id, titulo, duracao, canal."""
    url = validate_url(url)
    proc = run(
        [ytdlp(), "--no-playlist", "--no-warnings", "--skip-download", "-J",
         *_auth_args(cfg.get("download", {})), url],
        capture=True,
    )
    info = json.loads(proc.stdout or "{}")
    if info.get("_type") == "playlist" and info.get("entries"):
        info = info["entries"][0]
    return {
        "id": str(info.get("id") or "vod"),
        "title": info.get("title") or "sem-titulo",
        "duration": float(info.get("duration") or 0.0),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "webpage_url": info.get("webpage_url") or url,
        "extractor": info.get("extractor_key") or "",
    }


def download(
    url: str,
    dest_dir: Path,
    cfg: dict,
    *,
    start: str | float | None = None,
    end: str | float | None = None,
) -> Path:
    """Baixa o VOD (ou so a janela [start,end]) para dest_dir/source.*

    A janela economiza dados e disco - essencial em celular. Exige ffmpeg.
    """
    url = validate_url(url)
    dl = cfg.get("download", {})
    ensure_dir(dest_dir)

    existing = sorted(dest_dir.glob("source.*"))
    existing = [p for p in existing if p.suffix not in {".part", ".ytdl", ".tmp"}]
    if existing:
        log(f"fonte ja baixada: {existing[0].name} (reaproveitando)")
        return existing[0]

    height = int(dl.get("max_height", 720))
    cmd = [
        ytdlp(),
        "--no-playlist", "--no-warnings", "--no-progress", "--newline",
        "--retries", str(dl.get("retries", 10)),
        "--fragment-retries", str(dl.get("retries", 10)),
        "--concurrent-fragments", str(dl.get("concurrent_fragments", 4)),
        "-f", f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b",
        "--merge-output-format", "mp4",
        "-o", str(dest_dir / "source.%(ext)s"),
        *_auth_args(dl),
    ]
    if start is not None or end is not None:
        a = fmt_tc(parse_tc(start if start is not None else 0))
        b = fmt_tc(parse_tc(end)) if end is not None else "inf"
        cmd += ["--download-sections", f"*{a}-{b}", "--force-keyframes-at-cuts"]
        log(f"janela de download: {a} -> {b}")
    cmd.append(url)

    run(cmd, capture=True)
    produced = [p for p in sorted(dest_dir.glob("source.*"))
                if p.suffix not in {".part", ".ytdl", ".tmp"}]
    if not produced:
        raise RuntimeError("yt-dlp terminou sem produzir arquivo source.*")
    log(f"download concluido: {produced[0].name} "
        f"({produced[0].stat().st_size / 1e6:.1f} MB)")
    return produced[0]
