"""CLI do pipeline de cortes.

  python3 -m corte run <url> --clips 3 --vertical
  python3 -m corte detect work/twitch-123/source.mp4
  python3 -m corte cut video.mp4 --start 10:00 --end 10:40 -o corte.mp4
  python3 -m corte upload corte.mp4 --title "..." --dry-run
  python3 -m corte doctor
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import config
from .util import die, ensure_dir, load_dotenv, log, parse_tc


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", default=None, help="caminho do config.yaml")
    p.add_argument("--vertical", action="store_true", help="forca 9:16 (Shorts)")
    p.add_argument("--horizontal", action="store_true", help="forca 16:9")
    p.add_argument("--subs", action="store_true", help="queima legenda (exige ASR)")
    p.add_argument("--asr", default=None,
                   choices=["none", "whispercpp", "faster-whisper", "groq"])


def _apply_flags(cfg: dict, args) -> dict:
    if getattr(args, "vertical", False):
        cfg["cut"]["vertical"] = True
    if getattr(args, "horizontal", False):
        cfg["cut"]["vertical"] = False
    if getattr(args, "subs", False):
        cfg["cut"]["burn_subs"] = True
    if getattr(args, "asr", None):
        cfg["asr"]["backend"] = args.asr
    return cfg


def cmd_doctor(args) -> int:
    import os
    cfg = config.load(args.config)
    print("== dependencias ==")
    ok = True
    for tool, hint in [("ffmpeg", "pkg install ffmpeg"),
                       ("ffprobe", "pkg install ffmpeg"),
                       ("yt-dlp", "pip install -U yt-dlp")]:
        path = shutil.which(tool)
        print(f"  {tool:8} {path or 'AUSENTE  -> ' + hint}")
        ok = ok and bool(path)
    print("== python ==")
    for mod in ["requests", "yaml"]:
        try:
            __import__(mod)
            print(f"  {mod:8} ok")
        except ImportError:
            print(f"  {mod:8} AUSENTE -> pip install {'PyYAML' if mod == 'yaml' else mod}")
            ok = False
    print("== ASR ==")
    print(f"  backend  {cfg['asr']['backend']}")
    print("== credenciais (presenca, sem valor) ==")
    for key in ["YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "GROQ_API_KEY"]:
        print(f"  {key:18} {'definida' if os.environ.get(key) else '-'}")
    print("== saida ==")
    print(f"  work={cfg['paths']['work']}  out={cfg['paths']['out']}  "
          f"vertical={cfg['cut']['vertical']}  privacy={cfg['upload']['privacy']}")
    return 0 if ok else 1


def cmd_probe(args) -> int:
    from . import download
    cfg = config.load(args.config)
    print(json.dumps(download.probe(args.url, cfg), ensure_ascii=False, indent=2))
    return 0


def cmd_download(args) -> int:
    from . import download
    from .pipeline import workdir_for
    cfg = config.load(args.config)
    info = download.probe(args.url, cfg)
    dest = workdir_for(info, cfg)
    path = download.download(args.url, dest, cfg, start=args.start, end=args.end)
    print(path)
    return 0


def cmd_detect(args) -> int:
    from . import detect, transcribe
    cfg = _apply_flags(config.load(args.config), args)
    src = Path(args.video)
    if not src.is_file():
        die(f"arquivo nao encontrado: {src}")
    work = ensure_dir(src.parent)
    segments = transcribe.transcribe(src, work, cfg)
    cands = detect.find_candidates(src, segments, cfg, limit=args.clips)
    print(json.dumps(cands, ensure_ascii=False, indent=2))
    return 0


def cmd_cut(args) -> int:
    from .cut import cut, probe_report
    cfg = _apply_flags(config.load(args.config), args)
    dest = Path(args.output)
    cut(Path(args.video), parse_tc(args.start), parse_tc(args.end), dest, cfg,
        srt=Path(args.subtitles) if args.subtitles else None)
    print(json.dumps(probe_report(dest), indent=2))
    return 0


def cmd_upload(args) -> int:
    from . import upload as upmod
    cfg = config.load(args.config)
    meta = upmod.build_metadata(
        {"title": args.title, "start": 0, "score": 0},
        {"title": args.title, "webpage_url": args.source or "", "uploader": ""},
        cfg,
    )
    if args.privacy:
        meta["status"]["privacyStatus"] = args.privacy
    video_id = upmod.upload(Path(args.video), meta, dry_run=args.dry_run)
    print(video_id or "(dry-run)")
    return 0


def cmd_rank(args) -> int:
    """Ordena canais pela metrica publica disponivel.

    AVISO: `view_count` do VOD mais recente NAO e horas assistidas. E a
    metrica gratuita que da para medir sem API paga.
    """
    from .download import rank_channels
    cfg = config.load(args.config)
    rows = rank_channels(args.channels, cfg, platform=args.platform,
                         max_age_hours=args.max_age_hours,
                         min_duration=args.min_duration * 60)
    print(f"\n== transmissoes arquivadas nas ultimas {args.max_age_hours:.0f}h ==")
    print("   (ordenado por views do VOD; NAO e horas assistidas)")
    for r in rows:
        if r.get("eligible"):
            print(f"  #{r['rank']} {r['channel']:<16} views={r['view_count']:>9,} "
                  f"dur={r['duration'] / 60:6.1f}min  ha {r['age_hours']:5.1f}h  "
                  f"{r['title'][:42]}")
        elif r.get("ok"):
            print(f"  -- {r['channel']:<16} FORA: {r.get('reason', '')[:70]}")
        else:
            print(f"  -- {r['channel']:<16} INDISPONIVEL: {r.get('error', '')[:70]}")
    winner = next((r for r in rows if r.get("eligible")), None)
    if not winner:
        print("\nNenhum canal elegivel. Aumente --max-age-hours ou reduza --min-duration.")
    print("\nVENCEDOR_JSON " + json.dumps(winner or {}, ensure_ascii=False))
    if args.output:
        Path(args.output).write_text(
            json.dumps({"ranking": rows, "winner": winner}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    return 0 if winner else 1


def cmd_run(args) -> int:
    from .pipeline import run
    cfg = _apply_flags(config.load(args.config), args)
    manifest = run(args.url, cfg, clips=args.clips, start=args.start, end=args.end,
                   do_upload=args.upload, dry_run=args.dry_run, force=args.force)
    print(json.dumps(
        [{k: c[k] for k in ("rank", "start", "end", "score", "title", "file")
          if k in c} for c in manifest.get("clips", [])],
        ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="corte", description="pipeline de cortes de streamers")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="checa dependencias e credenciais")
    d.add_argument("--config", default=None)
    d.set_defaults(func=cmd_doctor)

    pr = sub.add_parser("probe", help="metadados do VOD")
    pr.add_argument("url")
    pr.add_argument("--config", default=None)
    pr.set_defaults(func=cmd_probe)

    dl = sub.add_parser("download", help="baixa o VOD (ou uma janela)")
    dl.add_argument("url")
    dl.add_argument("--start", default=None)
    dl.add_argument("--end", default=None)
    dl.add_argument("--config", default=None)
    dl.set_defaults(func=cmd_download)

    de = sub.add_parser("detect", help="lista highlights de um arquivo local")
    de.add_argument("video")
    de.add_argument("--clips", type=int, default=5)
    _add_common(de)
    de.set_defaults(func=cmd_detect)

    ct = sub.add_parser("cut", help="corta X->Y")
    ct.add_argument("video")
    ct.add_argument("--start", required=True, help="ex.: 1:02:03 ou 3723")
    ct.add_argument("--end", required=True)
    ct.add_argument("-o", "--output", required=True)
    ct.add_argument("--subtitles", default=None, help="arquivo .ass/.srt para queimar")
    _add_common(ct)
    ct.set_defaults(func=cmd_cut)

    up = sub.add_parser("upload", help="envia um mp4 ao YouTube")
    up.add_argument("video")
    up.add_argument("--title", required=True)
    up.add_argument("--source", default=None, help="URL de origem (credito)")
    up.add_argument("--privacy", default=None, choices=["private", "unlisted", "public"])
    up.add_argument("--dry-run", action="store_true")
    up.add_argument("--config", default=None)
    up.set_defaults(func=cmd_upload)

    rk = sub.add_parser("rank", help="ordena canais pela metrica publica disponivel")
    rk.add_argument("channels", nargs="+", help="logins dos canais")
    rk.add_argument("--platform", default="twitch", choices=["twitch", "youtube"])
    rk.add_argument("-o", "--output", default=None, help="salva ranking em JSON")
    rk.add_argument("--max-age-hours", type=float, default=24.0,
                    help="idade maxima do VOD (padrao 24h)")
    rk.add_argument("--min-duration", type=float, default=30.0,
                    help="duracao minima do VOD em minutos (padrao 30)")
    rk.add_argument("--config", default=None)
    rk.set_defaults(func=cmd_rank)

    rn = sub.add_parser("run", help="pipeline completo A->B->C")
    rn.add_argument("url")
    rn.add_argument("--clips", type=int, default=3)
    rn.add_argument("--start", default=None, help="janela do VOD a baixar")
    rn.add_argument("--end", default=None)
    rn.add_argument("--upload", action="store_true")
    rn.add_argument("--dry-run", action="store_true")
    rn.add_argument("--force", action="store_true", help="ignora cache/manifesto")
    _add_common(rn)
    rn.set_defaults(func=cmd_run)
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        log("interrompido pelo usuario", level="AVISO")
        return 130
    except Exception as exc:  # erro legivel em vez de traceback no celular
        die(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
