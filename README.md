# corte — pipeline de cortes de streamers (orçamento zero)

Baixa VOD → acha os melhores momentos → corta em 9:16 → publica no YouTube.
Roda **no Termux (Android)** sem depender de cota de CI, sem serviço pago e sem IA paga.

```
A. yt-dlp   →  B. detecção (áudio + fala)  →  corte FFmpeg 9:16  →  C. upload YouTube
```

## Por que não depende do GitHub Actions

A cota free do Actions é de 2.000 min/mês **em repositório privado**. Em repositório
**público os minutos são ilimitados**. Três caminhos, todos gratuitos:

| Caminho | Custo | Quando usar |
|---|---|---|
| **Termux local** (padrão) | zero, sem cota | sempre que o celular puder processar |
| Repositório público | zero, minutos ilimitados | se o código puder ser aberto |
| Runner self-hosted | zero, não consome cota | repo privado + máquina própria ligada |

O workflow `.github/workflows/cortes.yml` já está pronto para os dois últimos casos.

## Instalação (Termux)

```bash
pkg install -y git
git clone https://github.com/joeezeira/corte && cd corte
bash scripts/setup_termux.sh            # + --whisper para ASR offline
cp config.example.yaml config.yaml
export PYTHONPATH=src
python3 -m corte doctor
```

## Uso

### Pipeline completo
```bash
python3 -m corte run "https://www.twitch.tv/videos/123456789" --clips 3 --vertical
```

Economizando dados móveis — baixa só a janela que interessa:
```bash
python3 -m corte run "<url>" --start 1:05:00 --end 1:12:00 --clips 2 --vertical
```

Com legenda queimada (precisa de ASR):
```bash
python3 -m corte run "<url>" --clips 3 --vertical --asr whispercpp --subs
```

### Bloco A — baixar o VOD
```bash
python3 -m corte download "https://www.twitch.tv/videos/123456789" --start 10:00 --end 20:00
```
Equivalente direto em yt-dlp:
```bash
yt-dlp --no-playlist -f "bv*[height<=720]+ba/b[height<=720]" --merge-output-format mp4 \
  --download-sections "*00:10:00-00:20:00" --force-keyframes-at-cuts \
  --concurrent-fragments 4 -o "work/source.%(ext)s" "<url>"
```

### Bloco B — achar e cortar
```bash
python3 -m corte detect work/twitch-123/source.mp4 --clips 5     # lista candidatos (JSON)
python3 -m corte cut work/twitch-123/source.mp4 \
  --start 1:02:03 --end 1:02:45 -o out/corte.mp4 --vertical
```

### Bloco C — publicar
```bash
export YT_CLIENT_ID=... YT_CLIENT_SECRET=...
python3 scripts/oauth_youtube.py          # gera o YT_REFRESH_TOKEN (uma vez)
python3 -m corte upload out/corte.mp4 --title "Clutch insano" --dry-run
python3 -m corte upload out/corte.mp4 --title "Clutch insano" --privacy unlisted
```
Cota gratuita da YouTube Data API: 10.000 unidades/dia; um upload custa 1.600
→ **~6 vídeos por dia**. O padrão é `private`: nada vai ao ar sem você mandar.

## Como a detecção funciona

Sem IA paga. Três sinais combinados por frame de 0,1 s:

1. **Loudness** (RMS via `ffmpeg astats`), normalizado por mediana/MAD — imune a
   picos isolados e a áudio já comprimido.
2. **Palavras-chave** na transcrição (`clipa isso`, `não acredito`, `kkkkk`…),
   configuráveis em `config.yaml`, com normalização de acento e risada repetida.
3. **Taxa de fala** (palavras/s) — narração acelerada indica hype.

Depois: supressão de vizinhos (`min_gap`), corte mínimo de score (`min_score`) e,
com ASR ligado, alinhamento do início ao começo da fala (`snap_to_speech`).

ASR gratuito, à escolha: `whispercpp` (offline), `faster-whisper`, `groq`
(free tier) ou `none` (só áudio — funciona, mas sem palavras-chave nem legenda).

## Retomada

Cada VOD tem `work/<fonte>-<id>/manifest.json` com estágios, candidatos e cortes.
Se o Termux morrer no meio, rode o mesmo comando: ele reaproveita download,
transcrição, candidatos e cortes já prontos. `--force` recalcula tudo.

## Testes

```bash
python3 tests/run_tests.py     # 35 verificações, só precisa de ffmpeg, sem rede
```

## Segurança

- Segredos só em `.env`/variáveis de ambiente — nunca em `config.yaml` ou no git.
- Allowlist de hosts na URL de entrada (bloqueia `twitch.tv.evil.com`, `file://`).
- Sem `shell=True`; todo subprocesso recebe lista de argumentos.
- Nomes de arquivo passam por slug (sem path traversal).
- Logs sanitizam tokens antes de imprimir.
- Upload nasce `private`; publicar exige escolha explícita.

## Limites conhecidos

- Detecção por áudio não entende contexto: um grito de raiva pontua como um clutch.
  Palavras-chave reduzem isso; revise antes de publicar.
- Densidade de chat (sinal mais forte em cortes) ainda não é usada — ver CONTEXT.md.
- Encode no celular é lento: ~1 min de corte 1080x1920 leva alguns minutos em
  aparelho mediano. Use `--horizontal` ou `preset: ultrafast` se precisar de velocidade.
- Direitos: cortar VOD de terceiros exige permissão do streamer. O pipeline credita
  a fonte na descrição, o que não substitui autorização.
