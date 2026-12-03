#!/usr/bin/env python3
"""Descubre el endpoint real de consulta de saldo y guarda su forma.

Uso: python3 /app/descubrir.py [--card 0000000000000000]
"""
import base64
import json
import sys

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


def cuerpo_de(req):
    try:
        texto = req.post_data
        if texto:
            return texto
    except Exception:
        pass
    try:
        crudo = req.post_data_buffer
        if crudo:
            return "base64:" + base64.b64encode(crudo).decode()
    except Exception:
        pass
    return ""


def main():
    card = arg("--card", "0000000000000000")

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
            try:
                if req.resource_type not in ("xhr", "fetch", "document"):
                    return
                if "paysafecard" not in req.url:
                    return
                CAPTURAS.append({"metodo": req.method, "url": req.url,
                                 "cabeceras": dict(req.headers),
                                 "cuerpo": cuerpo_de(req)})
            except Exception:
                pass

        def al_responder(res):
            try:
                for c in CAPTURAS:
                    if c["url"] == res.url and "estado" not in c:
                        c["estado"] = res.status
                        try:
                            c["respuesta"] = res.text()[:2000]
                        except Exception:
                            c["respuesta"] = ""
            except Exception:
                pass

        pg.on("request", al_pedir)
        pg.on("response", al_responder)

        pg.goto(URL, wait_until="domcontentloaded", timeout=45000)
        pg.wait_for_timeout(4000)

        campos = pg.eval_on_selector_all(
            "input", "els => els.map(e => ({name: e.name, id: e.id, type: e.type, ph: e.placeholder}))")
        print("CAMPOS:", json.dumps(campos, ensure_ascii=False))

        campo = (pg.query_selector("#balance-checker-input")
                 or pg.query_selector("input[type=tel]")
                 or pg.query_selector("input[type=text]"))
        if campo:
            campo.click()
            campo.fill(card)
            print("CAMPO RELLENO:", card)
        else:
            print("SIN CAMPO DE TARJETA")

        pg.wait_for_timeout(600)

        pulsado = False
        for sel in ("form button[type=submit]", "button[type=submit]",
                    "#balance-checker-submit", "input[type=submit]"):
            for b in pg.query_selector_all(sel):
                if b.is_visible():
                    b.click()
                    pulsado = True
                    break
            if pulsado:
                break
        if not pulsado and campo:
            campo.press("Enter")
            pulsado = True
        print("ENVIADO:", pulsado)

        pg.wait_for_timeout(8000)

        resultado = {
            "url": URL,
            "campos": campos,
            "capturas": CAPTURAS,
            "html_final": pg.content()[:5000],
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
