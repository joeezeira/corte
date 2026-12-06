"""Utilidades compartilhadas: execucao de processos, tempo, slug, log sanitizado."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Iterable, Sequence

# ---------------------------------------------------------------- log

_SECRET_PAT = re.compile(
    r"(?i)(client_secret|refresh_token|access_token|api[_-]?key|authorization|bearer)"
    r"\s*[=:]\s*\"?([A-Za-z0-9._\-~+/]{8,})\"?"
)


def sanitize(text: str) -> str:
    """Remove valores que parecem segredo antes de qualquer log (LGPD / PUS)."""
    return _SECRET_PAT.sub(lambda m: f"{m.group(1)}=***", str(text))


def log(msg: str, *, level: str = "INFO") -> None:
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] {level:5} {sanitize(msg)}", flush=True)


def die(msg: str, code: int = 1) -> "NoReturn":  # type: ignore[valid-type]
    log(msg, level="ERRO")
    sys.exit(code)


# ---------------------------------------------------------------- processos


class ToolMissing(RuntimeError):
    pass


def require_tool(name: str, hint: str = "") -> str:
    path = shutil.which(name)
    if not path:
        raise ToolMissing(f"ferramenta ausente: {name}. {hint}".strip())
    return path


def run(
    cmd: Sequence[str],
    *,
    check: bool = True,
    capture: bool = True,
    stdin_text: str | None = None,
    timeout: int | None = None,
    quiet: bool = False,
) -> subprocess.CompletedProcess:
    """Executa sem shell (evita injecao). Retorna CompletedProcess."""
    if not quiet:
        log("$ " + " ".join(str(c) for c in cmd))
    proc = subprocess.run(  # noqa: S603  - lista, shell=False
        [str(c) for c in cmd],
        check=False,
        text=True,
        input=stdin_text,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        timeout=timeout,
    )
    if check and proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1500:]
        raise RuntimeError(
            f"comando falhou ({proc.returncode}): {' '.join(str(c) for c in cmd[:4])}...\n{sanitize(tail)}"
        )
    return proc


def ffmpeg() -> str:
    return require_tool("ffmpeg", "Termux: pkg install ffmpeg")


def ffprobe() -> str:
    return require_tool("ffprobe", "Termux: pkg install ffmpeg")


def media_duration(path: Path) -> float:
    proc = run(
        [
            ffprobe(), "-v", "error", "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1", str(path),
        ],
        quiet=True,
    )
    try:
        return float((proc.stdout or "0").strip())
    except ValueError:
        return 0.0


def has_audio(path: Path) -> bool:
    proc = run(
        [ffprobe(), "-v", "error", "-select_streams", "a", "-show_entries",
         "stream=index", "-of", "csv=p=0", str(path)],
        quiet=True,
    )
    return bool((proc.stdout or "").strip())


# ---------------------------------------------------------------- tempo

_TC = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)$")


def parse_tc(value: str | float | int) -> float:
    """Aceita 95, '95', '1:35', '01:01:35.5' -> segundos (float)."""
    if isinstance(value, (int, float)):
        return float(value)
    v = str(value).strip()
    if not v:
        raise ValueError("timecode vazio")
    m = _TC.match(v)
    if m:
        h = int(m.group(1) or 0)
        return h * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return float(v)  # levanta ValueError se invalido


def fmt_tc(seconds: float, *, comma: bool = False) -> str:
    """Segundos -> HH:MM:SS.mmm (ou ,mmm para SRT). Arredonda em ms com carry."""
    total_ms = int(round(max(0.0, float(seconds)) * 1000))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    sep = "," if comma else "."
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


# ---------------------------------------------------------------- nomes / arquivos


def slugify(text: str, *, maxlen: int = 60) -> str:
    """Nome de arquivo seguro: sem path traversal, sem unicode exotico."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    text = re.sub(r"-{2,}", "-", text)
    return (text or "clip")[:maxlen].strip("-") or "clip"


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    """Escrita atomica: evita manifest corrompido se o processo morrer."""
    ensure_dir(path.parent)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_dotenv(path: Path = Path(".env")) -> None:
    """Carrega .env sem dependencia externa. Nao sobrescreve o ambiente."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


def chunks(seq: Iterable, size: int):
    buf: list = []
    for item in seq:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf
