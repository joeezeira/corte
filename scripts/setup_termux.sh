#!/data/data/com.termux/files/usr/bin/bash
# Instala o pipeline no Termux (Android). Orcamento zero, sem root.
#   bash scripts/setup_termux.sh              # nucleo (yt-dlp + ffmpeg)
#   bash scripts/setup_termux.sh --whisper    # + whisper.cpp local (ASR offline)
set -euo pipefail

WITH_WHISPER=0
for arg in "$@"; do
  [ "$arg" = "--whisper" ] && WITH_WHISPER=1
done

echo "==> pacotes do sistema"
pkg update -y
pkg install -y python ffmpeg git

echo "==> dependencias python"
pip install --upgrade pip
pip install -U yt-dlp requests PyYAML

echo "==> acesso ao armazenamento (para salvar os cortes na Galeria)"
termux-setup-storage || echo "   (ignore se ja estava concedido)"

if [ "$WITH_WHISPER" = "1" ]; then
  echo "==> whisper.cpp (ASR offline e gratuito)"
  pkg install -y clang cmake make
  WDIR="$HOME/whisper.cpp"
  [ -d "$WDIR" ] || git clone --depth 1 https://github.com/ggml-org/whisper.cpp "$WDIR"
  cd "$WDIR"
  cmake -B build -DCMAKE_BUILD_TYPE=Release >/dev/null
  cmake --build build -j"$(nproc)" --config Release
  # modelo pequeno: ~75 MB, roda em celular mediano
  bash ./models/download-ggml-model.sh base
  BIN="$WDIR/build/bin/whisper-cli"
  [ -x "$BIN" ] || BIN="$WDIR/build/bin/main"
  cat <<EOF

  Adicione ao seu .env:
    WHISPER_CPP_BIN=$BIN
    WHISPER_CPP_MODEL=$WDIR/models/ggml-base.bin
EOF
  cd - >/dev/null
fi

echo
echo "==> verificacao"
cd "$(dirname "$0")/.."
PYTHONPATH=src python3 -m corte doctor || true

cat <<'EOF'

Pronto. Proximos passos:
  cp .env.example .env            # preencha so se for publicar no YouTube
  cp config.example.yaml config.yaml
  export PYTHONPATH=src
  python3 -m corte run "https://www.twitch.tv/videos/XXXX" --clips 3 --vertical

Dica de dados moveis: baixe so a janela que interessa
  python3 -m corte run "<url>" --start 1:05:00 --end 1:12:00 --clips 2 --vertical
EOF
