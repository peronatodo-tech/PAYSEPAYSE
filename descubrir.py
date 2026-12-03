#!/usr/bin/env python3
"""Descubre la forma del envio de consulta de saldo.

Uso: python3 /app/descubrir.py [--card 0000000000000000]
"""
import base64
import json
import re
import sys

URL = "https://www.paysafecard.com/es-es/consulta-de-saldo/"
UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")

TAPAR = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['es-ES', 'es', 'en']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
window.chrome = {runtime: {}};
const _q = navigator.permissions && navigator.permissions.query;
if (_q) navigator.permissions.query = (p) => (
  p.name === 'notifications'
    ? Promise.resolve({state: Notification.permission})
    : _q(p));
"""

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
                pg.wait_for_timeout(600)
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


def token_captcha(pg):
    for _ in range(30):
        try:
            t = pg.evaluate("""() => {
                const e = document.querySelector('[name=g-recaptcha-response]');
                if (e && e.value) return e.value;
                if (window.grecaptcha && grecaptcha.getResponse) {
                    const r = grecaptcha.getResponse();
                    if (r) return r;
                }
                return '';
            }""")
            if t:
                return t
        except Exception:
            pass
        pg.wait_for_timeout(500)
    return ""


def main():
    card = arg("--card", "0000000000000000")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        nav = pw.chromium.launch(headless=False, args=[
            "--no-sandbox", "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--window-size=1280,1024"])
        ctx = nav.new_context(user_agent=UA, locale="es-ES",
                              viewport={"width": 412, "height": 915},
                              device_scale_factor=2.6,
                              is_mobile=True, has_touch=True,
                              ignore_https_errors=True)
        ctx.add_init_script(TAPAR)
        pg = ctx.new_page()

        def al_pedir(req):
            try:
                if "paysafecard" not in req.url:
                    return
                if req.resource_type not in ("xhr", "fetch", "document"):
                    return
                CAPTURAS.append({"metodo": req.method, "url": req.url,
                                 "cuerpo": cuerpo_de(req)})
            except Exception:
                pass

        def al_responder(res):
            try:
                for c in CAPTURAS:
                    if c["url"] == res.url and "estado" not in c:
                        c["estado"] = res.status
                        try:
                            c["respuesta"] = res.text()[:3000]
                        except Exception:
                            c["respuesta"] = ""
            except Exception:
                pass

        pg.on("request", al_pedir)
        pg.on("response", al_responder)

        pg.goto(URL, wait_until="domcontentloaded", timeout=45000)
        pg.wait_for_timeout(6000)
        quitar_cookies(pg)

        campo = (pg.query_selector("#balance-checker-input")
                 or pg.query_selector("input[type=tel]")
                 or pg.query_selector("input[type=text]"))
        if not campo:
            print("SIN CAMPO")
            return
        try:
            campo.click(force=True, timeout=5000)
        except Exception:
            pass
        campo.fill(card, force=True, timeout=5000)
        print("RELLENO", card)

        pg.wait_for_timeout(1200)
        quitar_cookies(pg)

        tok = token_captcha(pg)
        print("TOKEN:", "si" if tok else "no", len(tok))

        boton = None
        for b in pg.query_selector_all("button"):
            try:
                if not b.is_visible():
                    continue
                if re.search(r"consulta|comprobar|saldo|continuar|enviar|siguiente",
                             (b.inner_text() or "").lower()):
                    boton = b
                    break
            except Exception:
                pass
        if not boton:
            for b in pg.query_selector_all("button[type=submit],form button"):
                try:
                    if b.is_visible():
                        boton = b
                        break
                except Exception:
                    pass

        if boton:
            try:
                boton.click(force=True, timeout=6000)
                print("CLIC BOTON")
            except Exception as e:
                print("CLIC FALLO:", str(e)[:120])
                boton = None

        if not boton:
            try:
                pg.evaluate("""(t) => {
                    const f = document.querySelector('form');
                    if (!f) return;
                    let e = document.querySelector('[name=g-recaptcha-response]');
                    if (!e) {
                        e = document.createElement('textarea');
                        e.name = 'g-recaptcha-response';
                        e.style.display = 'none';
                        f.appendChild(e);
                    }
                    e.value = t;
                    if (f.requestSubmit) f.requestSubmit(); else f.submit();
                }""", tok)
                print("ENVIO MANUAL")
            except Exception as e:
                print("ENVIO MANUAL FALLO:", str(e)[:120])

        pg.wait_for_timeout(12000)

        texto = ""
        try:
            texto = pg.inner_text("body")[:3000]
        except Exception:
            pass

        resultado = {
            "url": URL,
            "capturas": CAPTURAS,
            "captcha": bool(pg.query_selector(
                "img[src*=captcha],iframe[src*=captcha],#captcha,[class*=captcha]")),
            "texto": texto,
            "html_final": pg.content()[:6000],
        }
        with open("/data/psc-endpoint.json", "w", encoding="utf-8") as f:
            json.dump(resultado, f, ensure_ascii=False, indent=1)

        print("TITULO:", pg.title()[:120])
        print("TEXTO:", re.sub(r"\s+", " ", texto)[:900])
        print("CAPTURAS:", len(CAPTURAS))
        for c in CAPTURAS:
            if "consulta-de-saldo" in c["url"] and c["metodo"] == "POST":
                print("---")
                print(c["metodo"], c["url"][:300])
                print("estado:", c.get("estado"))
                print("respuesta:", (c.get("respuesta") or "")[:1200])

        ctx.close()
        nav.close()


if __name__ == "__main__":
    main()
