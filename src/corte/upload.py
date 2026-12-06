"""Bloco C: upload para o YouTube (Data API v3) usando apenas `requests`.

Evita google-api-python-client, que quebra com frequencia no Termux.
Segredos vem SOMENTE do ambiente/.env - nunca de config.yaml ou do repo.

Cota: 10.000 unidades/dia (gratuito). Um upload custa 1600 -> ~6 videos/dia.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .util import log, sanitize

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
CHUNK = 4 * 1024 * 1024  # 4 MB: seguro em rede movel
VALID_PRIVACY = {"private", "unlisted", "public"}


class UploadError(RuntimeError):
    pass


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise UploadError(
            f"{name} ausente. Rode scripts/oauth_youtube.py e preencha o .env"
        )
    return value


def access_token() -> str:
    """Troca o refresh_token por um access_token de curta duracao."""
    import requests

    resp = requests.post(
        TOKEN_URL,
        data={
            "client_id": _require_env("YT_CLIENT_ID"),
            "client_secret": _require_env("YT_CLIENT_SECRET"),
            "refresh_token": _require_env("YT_REFRESH_TOKEN"),
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise UploadError(f"falha ao renovar token (HTTP {resp.status_code}): "
                          f"{sanitize(resp.text[:300])}")
    token = resp.json().get("access_token")
    if not token:
        raise UploadError("resposta de token sem access_token")
    return token


def build_metadata(clip: dict, info: dict, cfg: dict) -> dict:
    up = cfg.get("upload", {})
    privacy = str(up.get("privacy", "private")).lower()
    if privacy not in VALID_PRIVACY:
        raise UploadError(f"upload.privacy invalido: {privacy!r}")
    ctx = {
        "title": clip.get("title") or info.get("title", "Corte"),
        "source_url": info.get("webpage_url", ""),
        "uploader": info.get("uploader", ""),
        "start": clip.get("start", 0),
        "score": clip.get("score", 0),
    }
    title = str(up.get("title_template", "{title}")).format(**ctx)[:100]
    desc = str(up.get("description_template", "")).format(**ctx)[:4900]
    return {
        "snippet": {
            "title": title or "Corte",
            "description": desc,
            "tags": list(up.get("tags", []))[:30],
            "categoryId": str(up.get("category_id", "20")),
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": bool(up.get("made_for_kids", False)),
        },
    }


def upload(video: Path, metadata: dict, *, dry_run: bool = False) -> str | None:
    """Upload resumable com retomada em falha de rede. Retorna o videoId."""
    import requests

    video = Path(video)
    size = video.stat().st_size
    privacy = metadata.get("status", {}).get("privacyStatus")
    log(f"upload: {video.name} ({size / 1e6:.1f} MB) "
        f"titulo={metadata['snippet']['title']!r} privacidade={privacy}")

    if dry_run:
        log("dry-run: nada foi enviado ao YouTube")
        return None

    token = access_token()
    init = requests.post(
        UPLOAD_URL,
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/*",
        },
        data=json.dumps(metadata).encode("utf-8"),
        timeout=60,
    )
    if init.status_code not in (200, 201):
        raise UploadError(f"init falhou (HTTP {init.status_code}): "
                          f"{sanitize(init.text[:400])}")
    session_url = init.headers.get("Location")
    if not session_url:
        raise UploadError("init sem header Location (sessao resumable)")

    offset = 0
    attempts = 0
    with video.open("rb") as fh:
        while offset < size:
            fh.seek(offset)
            data = fh.read(CHUNK)
            last = offset + len(data)
            resp = requests.put(
                session_url,
                headers={
                    "Content-Length": str(len(data)),
                    "Content-Range": f"bytes {offset}-{last - 1}/{size}",
                },
                data=data,
                timeout=300,
            )
            if resp.status_code in (200, 201):
                video_id = resp.json().get("id")
                log(f"upload concluido: https://youtu.be/{video_id}")
                return video_id
            if resp.status_code == 308:  # continuar
                rng = resp.headers.get("Range")
                offset = int(rng.split("-")[-1]) + 1 if rng else last
                attempts = 0
                log(f"progresso: {offset / size * 100:.0f}%")
                continue
            if resp.status_code in (500, 502, 503, 504) or resp.status_code == 429:
                attempts += 1
                if attempts > 5:
                    raise UploadError(f"desisti apos 5 tentativas (HTTP {resp.status_code})")
                wait = min(60, 2 ** attempts)
                log(f"HTTP {resp.status_code}: retry em {wait}s", level="AVISO")
                time.sleep(wait)
                continue
            raise UploadError(f"upload falhou (HTTP {resp.status_code}): "
                              f"{sanitize(resp.text[:400])}")
    raise UploadError("fim do arquivo sem confirmacao do YouTube")
