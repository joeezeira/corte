# CONTEXT.md — corte (pipeline de cortes de streamers)

Atualizado em 2026-12-06. Sem segredos neste arquivo.

Repositorio: https://github.com/joeezeira/corte (PUBLICO desde 2026-12-06).
Codigo no branch `main`. Minutos de GitHub Actions ilimitados por ser publico.

## Estado

**BLOCO 2/8 concluído (mecânicas).** Pipeline A→B→C funcional e testado ponta a
ponta com vídeo sintético. Nunca foi executado contra um VOD real da Twitch.

| Etapa | Situação |
|---|---|
| A. download (yt-dlp) | implementado; **não testado com rede real** |
| B. detecção (loudness + palavras-chave + taxa de fala) | implementado e testado |
| B. corte FFmpeg 16:9 / 9:16 blur / 9:16 crop / legenda | implementado e testado |
| C. upload YouTube (resumable, só `requests`) | implementado; testado só em dry-run |
| Retomada por manifesto | implementado e testado |
| ASR (whispercpp / faster-whisper / groq / none) | implementado; **não testado** |

## Decision log

- **DEC-01** Pipeline roda local no Termux. A cota de GitHub Actions acabou no repo
  privado; o pipeline não pode depender de CI.
- **DEC-02** (revisada em 2026-12-06) O usuário autorizou e tornou o repositório
  público — a sessão não tem permissão para alterar visibilidade (o proxy recusa
  escrita de configurações de repo com HTTP 403). Com repo público os minutos de
  Actions são ilimitados, o que resolve a cota esgotada.
- **DEC-03** ASR pago descartado. Backends gratuitos: whisper.cpp (offline),
  faster-whisper, Groq free tier. Padrão `none` — o pipeline funciona só com áudio.
- **DEC-04** Upload com `requests` puro em vez de `google-api-python-client`:
  menos dependências que quebram no Termux.
- **DEC-05** Legenda gerada em `.ass` com `PlayRes` 1080x1920 em vez de `.srt`.
  O `.srt` convertido pelo ffmpeg assume PlayRes 384x288 e o libass multiplica
  FontSize/MarginV, jogando a legenda para o meio do quadro (bug observado e corrigido).
- **DEC-06** `min_score` (padrão 1.2) descarta trechos sem energia; sem ele o
  detector devolvia clipes de ruído com score 0.001.
- **DEC-07** Privacidade de upload nasce `private`. Publicar exige escolha explícita.
  Isso ficou mais importante com o repo público: ninguém que leia o código consegue
  descobrir credenciais (só vivem em `.env`/secrets), e nenhum corte vai ao ar sozinho.
- **DEC-08** Autor dos commits usa o e-mail `noreply` do GitHub. O commit original
  gravava o Gmail pessoal, que em repositório público vira alvo de scraping.
- **DEC-09** `workflow_dispatch` só expõe o botão "Run workflow" se o arquivo estiver
  no branch padrão. Por isso o pipeline foi para o `main` por fast-forward (sem
  reescrever histórico) em vez de ficar apenas no branch de desenvolvimento.
- **DEC-10** Adicionado `ci.yml` separado do `cortes.yml`: valida instalação, testes
  e um corte 9:16 real a cada push, sem depender de VOD externo. Só é viável porque
  o repo é público (minutos ilimitados).

## Bugs corrigidos nesta sessão

1. `fmt_tc` gerava `00:00:60,000` (SRT inválido) por falta de carry nos ms.
2. `vertical_mode: crop` falhava em fonte 16:9 (`crop` maior que a imagem escalada);
   corrigido com `force_original_aspect_ratio=increase`.
3. `force_style` sobrescrevia o estilo do `.ass`, deixando a legenda minúscula.
4. Saída do `filter_complex` dependia de auto-map do ffmpeg; agora é `[vout]` explícito.

## Pendências (próximos blocos)

- **B3** Densidade de chat da Twitch como quarto sinal (GQL de replay do chat).
  É o sinal mais forte para highlight e hoje não é usado.
- **B4** Reframe com detecção de rosto/facecam em vez de recorte central fixo.
- **B5** Medir tempo real de encode em aparelho físico e definir orçamento.
  Hoje só há medição no container: 90 s de áudio analisados em 0,4 s;
  6 s de 1080x1920 encodados em ~3 s (CPU de servidor, **não** representa celular).
- **B6** Rate limit próprio no upload para não estourar as 10.000 unidades/dia.
- **B7** Teste com VOD real da Twitch (único caminho para validar o Bloco A).

## Diretrizes de preservação

- Não versionar `.env`, mídia, `work/`, `out/` (já no `.gitignore`).
- Manter a allowlist de hosts em `download.ALLOWED_HOSTS`.
- Manter `upload.privacy: private` como padrão.
- Não trocar `.ass` por `.srt` na queima de legenda (ver DEC-05).
- Não remover o manifesto: é o que torna o pipeline utilizável em celular.

## Próximo passo exato

Rodar contra um VOD real da Twitch no Termux:

```bash
export PYTHONPATH=src
python3 -m corte run "<url do VOD>" --start <HH:MM:SS> --end <HH:MM:SS> \
  --clips 2 --vertical
```

**Critério de aceite:** dois arquivos `.mp4` em `out/`, 1080x1920, com áudio,
duração entre 12 s e 60 s, e os trechos correspondendo a momentos de pico real
do VOD (conferência manual). Se o `yt-dlp` falhar em `--download-sections`,
registrar a mensagem e testar sem a janela antes de mudar o código.
