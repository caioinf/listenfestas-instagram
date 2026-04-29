#!/usr/bin/env python3
"""
Publica ou agenda carrosséis no Instagram @listenfestas via Meta Graph API.

Uso:
  # Publicar agora
  python3 publicar-instagram.py --tema pista-as-4h

  # Agendar (ISO 8601 no horário local)
  python3 publicar-instagram.py --tema pista-as-4h --horario "2026-05-03T18:00:00"

  # Ver status do token
  python3 publicar-instagram.py --check-token

Pré-requisitos:
  pip install requests python-dotenv pillow
  Servidor HTTP público para as imagens (o script usa imgbb.com gratuito se não configurar CDN).
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import warnings
warnings.filterwarnings("ignore")

import requests
from dotenv import load_dotenv
from typing import Optional, List

# ── Config ────────────────────────────────────────────────────────────────
BASE   = Path(__file__).parent
ENV    = BASE / ".env"
load_dotenv(ENV)

TOKEN       = os.environ["ACCESS_TOKEN"]
IG_ID       = os.environ["IG_ACCOUNT_ID"]
APP_ID      = os.environ["APP_ID"]
APP_SECRET  = os.environ["APP_SECRET"]
IMGBB_KEY   = os.environ.get("IMGBB_KEY", "")   # opcional — ver abaixo
CARROSSEL   = BASE / "carrossel"
GRAPH       = "https://graph.facebook.com/v19.0"

# ── Helpers ───────────────────────────────────────────────────────────────

def upload_imgbb(img_path: Path) -> str:
    """Faz upload de uma imagem no imgbb.com e retorna a URL pública."""
    if not IMGBB_KEY:
        print("  ✗ IMGBB_KEY não configurado no .env")
        print("    Crie conta gratuita em https://imgbb.com/api → cole a chave no .env como IMGBB_KEY=...")
        sys.exit(1)
    with open(img_path, "rb") as f:
        import base64
        data = base64.b64encode(f.read()).decode()
    unique_name = f"{img_path.stem}_{int(time.time())}"
    r = requests.post("https://api.imgbb.com/1/upload",
                      data={"key": IMGBB_KEY, "image": data, "name": unique_name},
                      timeout=30)
    r.raise_for_status()
    url = r.json()["data"]["display_url"]
    # Wait for CDN propagation before returning
    time.sleep(3)
    # Verify URL is accessible
    for attempt in range(5):
        try:
            head = requests.head(url, timeout=10, allow_redirects=True)
            if head.ok:
                break
        except Exception:
            pass
        print(f"  … aguardando CDN ({attempt+1}/5)")
        time.sleep(3)
    print(f"  ↑ {img_path.name} → {url}")
    return url


def create_image_container(image_url: str) -> str:
    """Cria container de imagem (item de carrossel)."""
    r = requests.post(f"{GRAPH}/{IG_ID}/media",
                      data={"image_url": image_url,
                            "is_carousel_item": "true",
                            "access_token": TOKEN},
                      timeout=30)
    if not r.ok:
        print(f"  ✗ API error {r.status_code}: {r.text}")
        r.raise_for_status()
    cid = r.json()["id"]
    print(f"  ✓ container criado: {cid}")
    return cid


def create_carousel_container(children: List[str], caption: str,
                               scheduled_time: Optional[int] = None) -> str:
    """Cria o container do carrossel."""
    payload = {
        "media_type":   "CAROUSEL",
        "children":     ",".join(children),
        "caption":      caption,
        "access_token": TOKEN,
    }
    if scheduled_time:
        payload["published"]       = "false"
        payload["scheduled_publish_time"] = str(scheduled_time)

    r = requests.post(f"{GRAPH}/{IG_ID}/media", data=payload, timeout=30)
    if not r.ok:
        print(f"  ✗ API error {r.status_code}: {r.text}")
        r.raise_for_status()
    cid = r.json()["id"]
    print(f"  ✓ carrossel container: {cid}")
    return cid


def publish_carousel(container_id: str) -> str:
    """Publica o carrossel imediatamente."""
    r = requests.post(f"{GRAPH}/{IG_ID}/media_publish",
                      data={"creation_id": container_id,
                            "access_token": TOKEN},
                      timeout=30)
    if not r.ok:
        print(f"  ✗ API error {r.status_code}: {r.text}")
        r.raise_for_status()
    media_id = r.json()["id"]
    print(f"  ✓ publicado! media_id: {media_id}")
    return media_id


def check_container_status(container_id: str, max_wait: int = 120) -> bool:
    """Aguarda o container ficar pronto (FINISHED)."""
    for i in range(max_wait // 5):
        r = requests.get(f"{GRAPH}/{container_id}",
                         params={"fields": "status_code", "access_token": TOKEN},
                         timeout=15)
        status = r.json().get("status_code", "")
        print(f"  … status: {status}", end="\r")
        if status == "FINISHED":
            print()
            return True
        if status == "ERROR":
            print(f"\n  ✗ erro no container: {r.json()}")
            return False
        time.sleep(5)
    print("\n  ✗ timeout aguardando container")
    return False


def check_token():
    """Exibe informações sobre o token atual."""
    r = requests.get(f"{GRAPH}/debug_token",
                     params={"input_token": TOKEN,
                             "access_token": f"{APP_ID}|{APP_SECRET}"},
                     timeout=15)
    data = r.json().get("data", {})
    exp  = data.get("expires_at", 0)
    exp_str = datetime.fromtimestamp(exp).strftime("%d/%m/%Y %H:%M") if exp else "não expira"
    scopes  = ", ".join(data.get("scopes", []))
    print(f"\nToken válido: {data.get('is_valid')}")
    print(f"Expira em:    {exp_str}")
    print(f"Permissões:   {scopes}\n")


def run(tema: str, horario: Optional[str]):
    pasta = CARROSSEL / tema
    if not pasta.exists():
        print(f"✗ Pasta não encontrada: {pasta}")
        sys.exit(1)

    slides = sorted(pasta.glob("slide*.jpg"))
    if not slides:
        print(f"✗ Nenhum slide*.jpg em {pasta}")
        sys.exit(1)

    legenda_path = pasta / "legenda-instagram.txt"
    caption = legenda_path.read_text(encoding="utf-8").strip() if legenda_path.exists() else ""

    print(f"\n── Tema: {tema}")
    print(f"   Slides: {[s.name for s in slides]}")
    if horario:
        print(f"   Agendado para: {horario}")
    print()

    # 1. Upload de cada slide
    print("1. Enviando imagens...")
    urls = [upload_imgbb(s) for s in slides]

    # 2. Criar containers individuais
    print("\n2. Criando containers de imagem...")
    children = [create_image_container(u) for u in urls]

    # Aguardar cada container ficar pronto
    print("\n3. Aguardando processamento...")
    for cid in children:
        if not check_container_status(cid):
            sys.exit(1)

    # 3. Criar container do carrossel
    print("\n4. Criando carrossel...")
    scheduled_ts = None
    if horario:
        dt = datetime.fromisoformat(horario).astimezone(timezone.utc)
        scheduled_ts = int(dt.timestamp())

    carousel_id = create_carousel_container(children, caption, scheduled_ts)

    if scheduled_ts:
        print(f"\n✅ Carrossel agendado para {horario}")
        print(f"   container_id: {carousel_id}")
        return

    # 4. Publicar
    print("\n5. Publicando...")
    media_id = publish_carousel(carousel_id)
    print(f"\n✅ Publicado com sucesso! https://www.instagram.com/p/{media_id}/")


# ── CLI ───────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Publica carrossel no @listenfestas")
    parser.add_argument("--tema",        help="Slug da pasta do tema (ex: pista-as-4h)")
    parser.add_argument("--horario",     help="Horário de agendamento ISO 8601 (ex: 2026-05-03T18:00:00)")
    parser.add_argument("--check-token", action="store_true", help="Verifica validade do token")
    args = parser.parse_args()

    if args.check_token:
        check_token()
    elif args.tema:
        run(args.tema, args.horario)
    else:
        parser.print_help()
