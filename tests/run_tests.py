#!/usr/bin/env python3
"""Suite de testes sem dependencias externas.

  python3 tests/run_tests.py            # usa video sintetico gerado na hora
Requer apenas ffmpeg. Nao acessa a rede.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corte import config, detect, pipeline, transcribe, upload  # noqa: E402
from corte.cut import clip_name, cut, probe_report, vertical_filter  # noqa: E402
from corte import download as dlmod  # noqa: E402
from corte.download import UrlRejected, validate_channel, validate_url  # noqa: E402
from corte.util import fmt_tc, parse_tc, run, slugify  # noqa: E402

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASSOU' if cond else 'FALHOU'}] {name}{(' - ' + detail) if detail else ''}")


def make_video(dest: Path, seconds: int = 90) -> Path:
    """Video sintetico com picos de audio em 30-34 s e 70-75 s."""
    run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=25:duration={seconds}",
        "-f", "lavfi", "-i",
        "aevalsrc='0.02*sin(1000*2*PI*t)*(1+30*(between(t,30,34)+between(t,70,75)))'"
        f":d={seconds}:s=44100",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
        "-c:a", "aac", "-b:a", "64k", "-shortest", str(dest),
    ], quiet=True)
    return dest


def _gray_region(video: Path, at: float) -> bytes:
    """Frame em escala de cinza da faixa inferior (onde a legenda aparece)."""
    import subprocess
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{at}",
         "-i", str(video), "-frames:v", "1",
         "-vf", "crop=iw:ih/5:0:ih*3/4,scale=64:24",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, check=True,
    )
    return proc.stdout


def _region_diff(a: Path, b: Path, *, at: float = 2.0) -> float:
    """Fracao de pixels da faixa inferior que mudaram de forma visivel."""
    ga, gb = _gray_region(a, at), _gray_region(b, at)
    if not ga or len(ga) != len(gb):
        return -1.0
    changed = sum(1 for x, y in zip(ga, gb) if abs(x - y) > 24)
    return changed / len(ga)


def test_unit() -> None:
    print("\n== unitarios ==")
    check("fmt_tc carry de ms", fmt_tc(59.9996, comma=True) == "00:01:00,000")
    check("parse_tc hh:mm:ss", abs(parse_tc("01:02:03.5") - 3723.5) < 1e-6)
    check("slugify sem traversal", "/" not in slugify("../../etc/passwd"))
    check("clip_name estavel", clip_name(1, "Clutch Insano!", 5.28) == "01-clutch-insano-s053.mp4")

    for bad in ["http://evil.com", "file:///etc/passwd", "https://twitch.tv.evil.com/x", ""]:
        try:
            validate_url(bad)
            check(f"allowlist bloqueia {bad!r}", False)
        except UrlRejected:
            check(f"allowlist bloqueia {bad!r}", True)
    check("allowlist aceita twitch", validate_url("https://www.twitch.tv/videos/1").endswith("/1"))

    for bad in ["../../etc", "ab", "canal com espaco", "evil.com/x", "x" * 30, ""]:
        try:
            validate_channel(bad)
            check(f"canal invalido bloqueado {bad!r}", False)
        except UrlRejected:
            check(f"canal invalido bloqueado {bad!r}", True)
    check("canal normalizado", validate_channel("@Alanzoka") == "alanzoka")

    import time as _t
    agora = _t.time()
    fake = {
        # highlight viral antigo e curto: NAO pode vencer (caso real observado)
        "coringa": {"channel": "coringa", "ok": True, "view_count": 459245,
                    "timestamp": int(agora - 350 * 24 * 3600), "duration": 59,
                    "age_hours": 8400.0, "upload_date": "20251220",
                    "title": "Trailer 2026", "url": "u1"},
        # live recente e longa: deve vencer mesmo com menos views
        "alanzoka": {"channel": "alanzoka", "ok": True, "view_count": 264029,
                     "timestamp": int(agora - 6 * 3600), "duration": 365 * 60,
                     "age_hours": 6.0, "upload_date": "20261206",
                     "title": "arkheron", "url": "u2"},
        # recente porem curto demais para cortar
        "paulinho": {"channel": "paulinho", "ok": True, "view_count": 999999,
                     "timestamp": int(agora - 2 * 3600), "duration": 300,
                     "age_hours": 2.0, "upload_date": "20261206",
                     "title": "clipe", "url": "u3"},
        "cellbit": {"channel": "cellbit", "ok": False, "error": "exige subscriber"},
    }
    orig_latest = dlmod.latest_vod
    dlmod.latest_vod = lambda name, cfg, platform="twitch": fake[name]
    try:
        rows = dlmod.rank_channels(["coringa", "alanzoka", "paulinho", "cellbit"],
                                   config.load())
    finally:
        dlmod.latest_vod = orig_latest
    by = {r["channel"]: r for r in rows}
    check("vence a live recente, nao o highlight viral",
          rows[0]["channel"] == "alanzoka", str(rows[0]["channel"]))
    check("highlight antigo descartado pela janela de 24h",
          by["coringa"].get("eligible") is False and "h (janela" in by["coringa"]["reason"])
    check("VOD curto descartado mesmo com mais views",
          by["paulinho"].get("eligible") is False and "min" in by["paulinho"]["reason"])
    check("canal indisponivel nao vira vencedor",
          by["cellbit"].get("eligible") is not True)
    check("so elegiveis recebem rank",
          rows[0].get("rank") == 1 and all("rank" not in r for r in rows[1:]))

    m = detect.build_keyword_matcher(["clipa", "nao acredito", "kkkk"])
    check("keyword com acento", m("Não acredito nisso") == 1)
    check("keyword risada longa", m("kkkkkkkk") == 1)
    check("keyword sem falso positivo", m("kk nada") == 0)

    ma = detect.moving_average([0, 0, 10, 0, 0], 3)
    check("media movel centrada", abs(ma[2] - 10 / 3) < 1e-9)

    srt = transcribe.to_srt([{"start": 10, "end": 12, "text": "olha isso"}],
                            offset=9.0, window=(9.0, 20.0))
    check("srt rebaseado", "00:00:01,000 --> 00:00:03,000" in srt)
    ass = transcribe.to_ass([{"start": 10, "end": 12, "text": "olha isso"}], offset=9.0)
    check("ass com PlayRes real", "PlayResX: 1080" in ass and "PlayResY: 1920" in ass)

    cfg = config.load()
    check("privacidade padrao segura", cfg["upload"]["privacy"] == "private")
    try:
        bad_cfg = config.load()
        bad_cfg["upload"]["privacy"] = "publico"
        upload.build_metadata({}, {}, bad_cfg)
        check("rejeita privacy invalido", False)
    except upload.UploadError:
        check("rejeita privacy invalido", True)
    check("filtro crop cobre o quadro",
          "force_original_aspect_ratio=increase" in vertical_filter("crop"))


def test_media(tmp: Path) -> None:
    print("\n== midia (ffmpeg real) ==")
    src = make_video(tmp / "vod.mp4")
    check("video sintetico criado", src.stat().st_size > 10_000)

    series = detect.loudness_series(src, hop=0.1)
    check("serie de loudness", 880 < len(series) < 920, f"{len(series)} frames")
    check("pico mais alto que base", series[310] - series[100] > 20,
          f"{series[310]:.1f} dB vs {series[100]:.1f} dB")

    cfg = config.load()
    cfg["detect"].update(skip_head=5.0, skip_tail=2.0, clip_pre=5.0, clip_post=10.0,
                         min_gap=20.0, min_duration=8.0)
    cands = detect.find_candidates(src, [], cfg, limit=5)
    peaks = sorted(round(c["peak"]) for c in cands)
    check("detecta exatamente os 2 picos", len(cands) == 2, f"picos={peaks}")
    check("picos nas posicoes certas",
          any(28 <= p <= 36 for p in peaks) and any(68 <= p <= 77 for p in peaks),
          f"{peaks}")

    cfg["cut"].update(vertical=False, burn_subs=False)
    h = cut(src, 28.0, 42.0, tmp / "h.mp4", cfg)
    rh = probe_report(h)
    check("corte 16:9 com duracao certa", abs(rh["duration"] - 14.0) < 0.3, str(rh["duration"]))
    check("corte 16:9 com audio", rh["acodec"] == "aac")

    for mode in ("blur", "crop"):
        cfg["cut"].update(vertical=True, vertical_mode=mode)
        v = cut(src, 28.0, 34.0, tmp / f"v_{mode}.mp4", cfg)
        rv = probe_report(v)
        check(f"vertical {mode} = 1080x1920",
              (rv["width"], rv["height"]) == (1080, 1920), f"{rv['width']}x{rv['height']}")

    segs = [{"start": 30.0, "end": 33.0, "text": "olha isso mano nao acredito"}]
    ass = tmp / "c.ass"
    ass.write_text(transcribe.to_ass(segs, offset=28.0, window=(28.0, 42.0)), encoding="utf-8")
    cfg["cut"].update(vertical=True, vertical_mode="blur", burn_subs=True)
    s_clip = cut(src, 28.0, 34.0, tmp / "v_subs.mp4", cfg, srt=ass)
    cfg["cut"]["burn_subs"] = False
    n_clip = cut(src, 28.0, 34.0, tmp / "v_nosubs.mp4", cfg)
    control = _region_diff(n_clip, n_clip, at=2.0)
    check("comparador de pixels calibrado", control == 0.0, f"controle={control}")
    diff = _region_diff(s_clip, n_clip, at=2.0)
    check("legenda renderizada na faixa inferior", diff > 0.04,
          f"{diff * 100:.1f}% dos pixels da faixa mudaram")


def test_pipeline(tmp: Path) -> None:
    """Pipeline completo com download simulado (sem rede)."""
    print("\n== pipeline (download simulado) ==")
    src = make_video(tmp / "fonte.mp4", seconds=90)
    info = {"id": "999", "title": "Live de teste", "duration": 90.0,
            "uploader": "canal", "webpage_url": "https://www.twitch.tv/videos/999",
            "extractor": "Twitch"}

    from corte import download as dl
    orig_probe, orig_dl = dl.probe, dl.download
    dl.probe = lambda url, cfg: dict(info)

    def fake_download(url, dest, cfg, start=None, end=None):
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / "source.mp4"
        if not target.exists():
            shutil.copy(src, target)
        return target

    dl.download = fake_download
    pipeline.download.probe = dl.probe
    pipeline.download.download = fake_download
    try:
        cfg = config.load()
        cfg["paths"] = {"work": str(tmp / "work"), "out": str(tmp / "out")}
        cfg["detect"].update(skip_head=5.0, skip_tail=2.0, clip_pre=5.0,
                             clip_post=10.0, min_gap=20.0, min_duration=8.0)
        cfg["cut"].update(vertical=True, vertical_mode="blur")

        man = pipeline.run("https://www.twitch.tv/videos/999", cfg, clips=2)
        clips = man.get("clips", [])
        check("pipeline gerou 2 cortes", len(clips) == 2, f"{len(clips)}")
        check("arquivos existem", all(Path(c["file"]).is_file() for c in clips))
        check("cortes em 9:16", all(c["probe"]["height"] == 1920 for c in clips))
        check("manifesto gravado",
              (Path(cfg["paths"]["work"]) / "twitch-999" / "manifest.json").is_file())

        mtimes = {c["file"]: Path(c["file"]).stat().st_mtime_ns for c in clips}
        man2 = pipeline.run("https://www.twitch.tv/videos/999", cfg, clips=2)
        same = all(Path(f).stat().st_mtime_ns == t for f, t in mtimes.items())
        check("retomada nao re-encoda", same and len(man2.get("clips", [])) == 2)

        up = pipeline.run("https://www.twitch.tv/videos/999", cfg, clips=2,
                          do_upload=True, dry_run=True)
        check("upload dry-run nao quebra", "clips" in up)
    finally:
        dl.probe, dl.download = orig_probe, orig_dl
        pipeline.download.probe, pipeline.download.download = orig_probe, orig_dl


def main() -> int:
    if not shutil.which("ffmpeg"):
        print("ffmpeg ausente: nao da para testar midia")
        return 2
    with tempfile.TemporaryDirectory(prefix="corte-test-") as d:
        tmp = Path(d)
        test_unit()
        test_media(tmp)
        test_pipeline(tmp)
    print(f"\n{'=' * 50}\nPASSOU: {len(PASS)}   FALHOU: {len(FAIL)}")
    for f in FAIL:
        print("  falhou:", f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
