"""Configuracao: defaults -> config.yaml -> variaveis de ambiente -> flags CLI."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None

DEFAULTS: dict[str, Any] = {
    "paths": {
        "work": "work",          # downloads, audio, transcricao, manifest
        "out": "out",            # cortes finais
    },
    "download": {
        "max_height": 720,       # 720p basta para Shorts/Reels e poupa dado
        "concurrent_fragments": 4,
        "retries": 10,
        "cookies_from_browser": None,   # ex.: "chrome" (VOD de subscriber)
        "cookies_file": None,
    },
    "asr": {
        "backend": "none",       # none | whispercpp | faster-whisper | groq
        "language": "pt",
        "model": "base",         # faster-whisper: tiny/base/small | groq: whisper-large-v3-turbo
        "whispercpp_bin": None,  # ou env WHISPER_CPP_BIN
        "whispercpp_model": None,# ou env WHISPER_CPP_MODEL
        "chunk_seconds": 540,    # fatias para o backend groq (limite de 25 MB)
    },
    "detect": {
        "hop": 0.1,              # resolucao da serie de loudness (s)
        "smooth_window": 3.0,    # janela de media movel (s)
        "clip_pre": 16.0,        # segundos antes do pico
        "clip_post": 24.0,       # segundos depois do pico
        "min_duration": 12.0,
        "max_duration": 60.0,
        "min_gap": 45.0,         # distancia minima entre dois cortes (s)
        "min_score": 1.2,        # abaixo disso o trecho e ruido: nao vira corte
        "skip_head": 30.0,       # ignora inicio do VOD (tela de espera)
        "skip_tail": 15.0,
        "weight_loudness": 1.0,
        "weight_keyword": 2.0,
        "weight_rate": 0.6,      # palavras por segundo (hype na fala)
        "snap_to_speech": True,  # alinha corte ao inicio de fala
        "keywords": [
            "clipa", "clipou", "clip isso", "corta isso", "isso ai",
            "nao acredito", "meu deus", "que isso", "olha isso", "olha o que",
            "caralho", "porra", "mano do ceu", "insano", "absurdo", "surreal",
            "lendario", "bugou", "clutch", "ace", "pentakill", "headshot",
            "chocado", "gritaria", "chorei", "morri de rir", "kkkk", "hahaha",
        ],
    },
    "cut": {
        "vertical": False,
        "vertical_mode": "blur",  # blur | crop
        "burn_subs": False,
        "crf": 20,
        "preset": "veryfast",
        "audio_bitrate": "128k",
        "fps": None,              # None = mantem do fonte
        "font_size": 64,       # em pixels reais (PlayRes 1080x1920)
        "margin_v": 260,       # distancia do rodape: acima da UI do Shorts
    },
    "upload": {
        "enabled": False,
        "privacy": "private",     # private | unlisted | public  (default seguro)
        "category_id": "20",      # Gaming
        "title_template": "{title} #shorts",
        "description_template": "Corte automatico.\nFonte: {source_url}\nCanal: {uploader}",
        "tags": ["cortes", "shorts", "live"],
        "made_for_kids": False,
    },
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _env_overrides() -> dict:
    """CORTE__SECAO__CHAVE=valor  ->  {"secao": {"chave": valor}}"""
    over: dict = {}
    for key, raw in os.environ.items():
        if not key.startswith("CORTE__"):
            continue
        parts = [p.lower() for p in key[len("CORTE__"):].split("__") if p]
        if len(parts) < 2:
            continue
        val: Any = raw
        low = raw.strip().lower()
        if low in {"true", "false"}:
            val = low == "true"
        elif low in {"none", "null", ""}:
            val = None
        else:
            try:
                val = int(raw) if raw.strip().lstrip("-").isdigit() else float(raw)
            except ValueError:
                val = raw
        node = over
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = val
    return over


def load(path: str | Path | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    candidate = Path(path) if path else Path("config.yaml")
    if candidate.is_file():
        if yaml is None:
            raise RuntimeError("PyYAML ausente: pip install PyYAML")
        data = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError(f"{candidate} deve conter um mapeamento YAML")
        cfg = _deep_merge(cfg, data)
    return _deep_merge(cfg, _env_overrides())
