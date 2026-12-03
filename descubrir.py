#!/usr/bin/env python3
"""Descubre el endpoint real de consulta de saldo y guarda su forma.

Uso: python3 /app/descubrir.py [--card 0000000000000000] [--pin 0000]
"""
import json
import sys
import time
from urllib.parse import urlparse

URL = "https://www.paysafecard.com/es-es/consulta-de-saldo/"
UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")

CAPTURAS = []


def arg(nombre, defecto):
    if nombre in sys.argv:
        try:
            return sys.argv[sys.argv.index(nombre) + 1]
        except IndexError:
            pass
    return defecto


def main():
    card = arg("--card", "0000000000000000")
    pin = arg("--pin", "0000")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        nav = pw.chromium.launch(headless=True, args=[
            "--no-sandbox", "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled"])
        ctx = nav.new_context(user_agent=UA, locale="es-ES",
                              viewport={"width": 412, "height": 915},
                              is_mobile=True, has_touch=True,
                              ignore_https_errors=True)
        pg = ctx.new_page()

        def al_pedir(req):
            if req.resource_type in ("xhr", "fetch"):
                CAPTURAS.append({
                    "metodo": req.method,
                    "url": req.url,
                    "cabeceras": dict(req.headers),
                    "cuerpo": req.post_data or "",
                })

        def al_responder(res):
            for c in CAPTURAS:
                if c["url"] == res.url and "estado" not in c:
                    c["estado"] = res.status
                    try:
                        c["respuesta"] = res.text()[:2000]
                    except Exception:
                        c["respuesta"] = ""

        pg.on("request", al_pedir)
        pg.on("response", al_responder)

        pg.goto(URL, wait_until="domcontentloaded", timeout=45000)
        pg.wait_for_timeout(3000)

        campos = pg.eval_on_selector_all(
            "input", "els => els.map(e => ({name: e.name, id: e.id, type: e.type, ph: e.placeholder}))")
        print("CAMPOS:", json.dumps(campos, ensure_ascii=False))

        numeros = pg.query_selector_all("input[type=text],input[type=tel],input[inputmode=numeric]")
        if numeros:
            numeros[0].fill(card)
        pines = pg.query_selector_all("input[type=password],input[type=tel]")
        if len(pines) > 1:
            pines[-1].fill(pin)

        botones = pg.query_selector_all("button[type=submit],input[type=submit],button")
        for b in botones:
            if b.is_visible():
                b.click()
                break
        pg.wait_for_timeout(6000)

        resultado = {
            "url": URL,
            "campos": campos,
            "capturas": CAPTURAS,
            "html_final": pg.content()[:4000],
            "captcha": bool(pg.query_selector(
                "img[src*=captcha],iframe[src*=captcha],#captcha,[class*=captcha]")),
        }
        with open("/data/psc-endpoint.json", "w", encoding="utf-8") as f:
            json.dump(resultado, f, ensure_ascii=False, indent=1)
        print(json.dumps({k: v for k, v in resultado.items() if k != "html_final"},
                         ensure_ascii=False)[:4000])
        ctx.close()
        nav.close()


if __name__ == "__main__":
    main()
