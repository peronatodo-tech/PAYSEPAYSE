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


def quitar_cookies(pg):
    for sel in ("#onetrust-accept-btn-handler", "#onetrust-reject-all-handler"):
        try:
            b = pg.query_selector(sel)
            if b and b.is_visible():
                b.click(force=True, timeout=3000)
                pg.wait_for_timeout(800)
        except Exception:
            pass
    try:
        pg.evaluate("""() => {
            for (const id of ['onetrust-consent-sdk', 'onetrust-banner-sdk']) {
                const e = document.getElementById(id);
                if (e) e.remove();
            }
            document.querySelectorAll('.onetrust-pc-dark-filter').forEach(e => e.remove());
            document.body.style.overflow = 'auto';
        }""")
    except Exception:
        pass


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
        quitar_cookies(pg)

        campos = pg.eval_on_selector_all(
            "input", "els => els.map(e => ({name: e.name, id: e.id, type: e.type, ph: e.placeholder}))")
        print("CAMPOS:", json.dumps(campos, ensure_ascii=False))

        campo = (pg.query_selector("#balance-checker-input")
                 or pg.query_selector("input[type=tel]")
                 or pg.query_selector("input[type=text]"))
        if campo:
            try:
                campo.click(force=True, timeout=5000)
            except Exception:
                pass
            campo.fill(card, force=True, timeout=5000)
            print("CAMPO RELLENO:", card)
        else:
            print("SIN CAMPO DE TARJETA")

        pg.wait_for_timeout(800)
        quitar_cookies(pg)

        pulsado = False
        for sel in ("form button[type=submit]", "button[type=submit]",
                    "#balance-checker-submit", "input[type=submit]"):
            for b in pg.query_selector_all(sel):
                try:
                    if b.is_visible():
                        b.click(force=True, timeout=4000)
                        pulsado = True
                        break
                except Exception:
                    pass
            if pulsado:
                break

        if not pulsado:
            try:
                pg.evaluate("""() => {
                    const f = document.querySelector('form');
                    if (f && f.requestSubmit) f.requestSubmit();
                    else if (f) f.submit();
                }""")
                pulsado = True
                print("ENVIADO por requestSubmit")
            except Exception as e:
                print("SIN ENVIAR:", e)

        pg.wait_for_timeout(9000)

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

        print("TITULO:", pg.title()[:120])
        print("CAPTURAS:", len(CAPTURAS))
        for c in CAPTURAS:
            print("---")
            print(c["metodo"], c["url"][:300])
            print("cuerpo:", (c["cuerpo"] or "")[:400])
            print("estado:", c.get("estado"))
            print("respuesta:", (c.get("respuesta") or "")[:400])

        ctx.close()
        nav.close()


if __name__ == "__main__":
    main()
