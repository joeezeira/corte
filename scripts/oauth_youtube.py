#!/usr/bin/env python3
"""Gera o YT_REFRESH_TOKEN uma unica vez (OAuth loopback 127.0.0.1).

Uso:
  1. Google Cloud Console -> APIs -> ative "YouTube Data API v3"
  2. Credenciais -> Criar -> ID do cliente OAuth -> tipo "App para computador"
  3. export YT_CLIENT_ID=... YT_CLIENT_SECRET=...
  4. python3 scripts/oauth_youtube.py
  5. Abra a URL impressa no navegador DO MESMO aparelho e autorize.
  6. Copie o refresh token para o .env (NUNCA para o git).
"""
from __future__ import annotations

import os
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

PORT = 8765
REDIRECT = f"http://127.0.0.1:{PORT}/"
SCOPE = "https://www.googleapis.com/auth/youtube.upload"
code_holder: dict[str, str] = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        query = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(query)
        code_holder.update({k: v[0] for k, v in params.items()})
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        ok = "code" in code_holder
        self.wfile.write(
            ("<h2>Pode fechar esta aba.</h2>" if ok else "<h2>Autorizacao negada.</h2>")
            .encode("utf-8")
        )

    def log_message(self, *_args):  # silencia o log do http.server
        pass


def main() -> int:
    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        print("ERRO: defina YT_CLIENT_ID e YT_CLIENT_SECRET no ambiente.")
        return 2

    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
    })
    print("\nAbra esta URL e autorize:\n")
    print(auth_url, "\n")
    try:
        webbrowser.open(auth_url)
    except Exception:
        pass

    server = HTTPServer(("127.0.0.1", PORT), Handler)
    print(f"aguardando retorno em {REDIRECT} ...")
    server.handle_request()
    code = code_holder.get("code")
    if not code:
        print("ERRO: nenhum code recebido.", code_holder.get("error", ""))
        return 1

    resp = requests.post("https://oauth2.googleapis.com/token", data={
        "code": code, "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": REDIRECT, "grant_type": "authorization_code",
    }, timeout=30)
    if resp.status_code != 200:
        print("ERRO ao trocar o code:", resp.status_code, resp.text[:300])
        return 1
    refresh = resp.json().get("refresh_token")
    if not refresh:
        print("ERRO: sem refresh_token. Revogue o acesso e repita com prompt=consent.")
        return 1
    print("\n== cole no .env (fora do git) ==")
    print(f"YT_CLIENT_ID={client_id}")
    print("YT_CLIENT_SECRET=<o mesmo que voce ja tem>")
    print(f"YT_REFRESH_TOKEN={refresh}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
