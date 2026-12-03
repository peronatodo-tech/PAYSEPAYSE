#!/usr/bin/env python3
"""Aviso por Telegram. Necesita TELEGRAM_TOKEN y TELEGRAM_CHAT."""
import os

import transporte

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT = os.environ.get("TELEGRAM_CHAT", "").strip()


def activo():
    return bool(TOKEN and CHAT)


def enviar(texto):
    if not activo():
        return False
    try:
        r = transporte.pedir("https://api.telegram.org/bot%s/sendMessage" % TOKEN,
                             metodo="POST", plazo=15,
                             json_body={"chat_id": CHAT, "text": texto[:3800],
                                        "disable_web_page_preview": True})
        return r.codigo == 200
    except Exception:
        return False
