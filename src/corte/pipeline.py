"""Orquestracao A->B->C com manifesto: retoma de onde parou."""
from __future__ import annotations

from pathlib import Path

from . import cut as cutmod
from . import detect, download, transcribe
from .util import ensure_dir, log, media_duration, read_json, slugify, write_json


def workdir_for(info: dict, cfg: dict) -> Path:
    base = Path(cfg["paths"]["work"])
    return ensure_dir(base / f"{slugify(info.get('extractor', 'src'), maxlen=12)}-{info['id']}")


def _title_for(clip: dict, info: dict) -> str:
    """Titulo a partir da fala do trecho; cai para o titulo do VOD."""
    text = (clip.get("text") or "").strip()
    if len(text) >= 12:
        words = text.split()
        return " ".join(words[:9]).strip(" ,.!?-")[:70]
    return f"{info.get('title', 'Corte')} [{int(clip['start'] // 60)}min]"[:70]


def run(
    url: str,
    cfg: dict,
    *,
    clips: int = 3,
    start=None,
    end=None,
    do_upload: bool = False,
    dry_run: bool = False,
    force: bool = False,
) -> dict:
    info = download.probe(url, cfg)
    log(f"VOD: {info['title']!r} | {info['duration'] / 60:.1f} min | canal={info['uploader']}")

    work = workdir_for(info, cfg)
    manifest_path = work / "manifest.json"
    manifest = read_json(manifest_path, {}) or {}
    if force:
        manifest = {}
    manifest.setdefault("info", info)
    manifest.setdefault("stages", {})

    # --- A. download -----------------------------------------------------
    src = download.download(url, work, cfg, start=start, end=end)
    manifest["source"] = str(src)
    manifest["stages"]["download"] = True
    write_json(manifest_path, manifest)

    local_duration = media_duration(src)

    # --- B0. transcricao (opcional) --------------------------------------
    segments = transcribe.transcribe(src, work, cfg, force=force)
    manifest["stages"]["transcribe"] = True
    write_json(manifest_path, manifest)

    # --- B1. deteccao ----------------------------------------------------
    cands = manifest.get("candidates") if not force else None
    if not cands:
        cands = detect.find_candidates(src, segments, cfg, limit=clips,
                                       duration=local_duration)
        manifest["candidates"] = cands
        write_json(manifest_path, manifest)
    else:
        log(f"{len(cands)} candidatos em cache (use --force para recalcular)")
    if not cands:
        log("nada a cortar", level="AVISO")
        return manifest

    # --- B2. corte -------------------------------------------------------
    outdir = ensure_dir(Path(cfg["paths"]["out"]) / work.name)
    results = manifest.get("clips", []) if not force else []
    done = {c["file"] for c in results if Path(c["file"]).is_file()}
    for cand in cands[:clips]:
        title = _title_for(cand, info)
        dest = outdir / cutmod.clip_name(cand["rank"], title, cand["score"])
        if str(dest) in done:
            log(f"corte ja existe: {dest.name}")
            continue
        subs = None
        if segments and cfg["cut"].get("burn_subs"):
            subs = work / f"clip{cand['rank']:02d}.ass"
            subs.write_text(
                transcribe.to_ass(
                    segments, offset=cand["start"],
                    window=(cand["start"], cand["end"]),
                    font_size=int(cfg["cut"].get("font_size", 64)),
                    margin_v=int(cfg["cut"].get("margin_v", 260)),
                ),
                encoding="utf-8",
            )
        cutmod.cut(src, cand["start"], cand["end"], dest, cfg, srt=subs)
        entry = {**cand, "title": title, "file": str(dest),
                 "probe": cutmod.probe_report(dest)}
        results = [r for r in results if r.get("rank") != cand["rank"]] + [entry]
        manifest["clips"] = sorted(results, key=lambda r: r["rank"])
        write_json(manifest_path, manifest)
    manifest["stages"]["cut"] = True
    write_json(manifest_path, manifest)

    # --- C. upload -------------------------------------------------------
    if do_upload or cfg["upload"].get("enabled"):
        from . import upload as upmod
        for entry in manifest.get("clips", []):
            if entry.get("youtube_id"):
                log(f"ja publicado: {entry['youtube_id']}")
                continue
            meta = upmod.build_metadata(entry, info, cfg)
            video_id = upmod.upload(Path(entry["file"]), meta, dry_run=dry_run)
            if video_id:
                entry["youtube_id"] = video_id
                write_json(manifest_path, manifest)
        manifest["stages"]["upload"] = True
        write_json(manifest_path, manifest)

    log(f"manifesto: {manifest_path}")
    return manifest
