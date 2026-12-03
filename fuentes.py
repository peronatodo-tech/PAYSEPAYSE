#!/usr/bin/env python3
"""Recolecta claves de fuentes publicas hacia la cola."""
import html
import os
import re
import sys
import time
from urllib.parse import quote

from bip_utils import Bip39SeedGenerator

import transporte

COLA = "/data/cola.txt"
VISTOS = "/data/vistos.txt"

HEX64 = re.compile(r"\b(?:0x)?[0-9a-fA-F]{64}\b")
WIF = re.compile(r"\b[5KLc][1-9A-HJ-NP-Za-km-z]{50,51}\b")
SEMILLA = re.compile(r"\b[a-z]{3,8}(?: [a-z]{3,8}){11,23}\b")

CONSULTAS_GH = [
    "PRIVATE_KEY=0x",
    "filename:.env PRIVATE_KEY",
    "privateKey language:JSON",
    "mnemonic language:JSON",
    "secretPhrase",
    "filename:wallet.json",
    "filename:.env",
    "xprv",
]

BASURA = {"0" * 64, "0" * 63 + "1", " ".join(["abandon"] * 11 + ["about"])}


def arg(nombre, defecto=None):
    if nombre in sys.argv:
        try:
            return sys.argv[sys.argv.index(nombre) + 1]
        except IndexError:
            pass
    return defecto


def limpiar(f):
    t = re.sub(r"<[^>]+>", " ", f or "")
    t = html.unescape(t)
    return t.replace("\\n", " ").replace('\\"', '"').replace("\\/", "/")


def semilla_valida(m):
    try:
        Bip39SeedGenerator(m).Generate()
        return True
    except Exception:
        return False


def extraer(texto):
    t = limpiar(texto)
    salida = []
    for rx in (HEX64, WIF):
        for m in rx.findall(t):
            m = m.strip().strip("'\"`,;()")
            if m and m not in BASURA:
                salida.append(m)
    for m in SEMILLA.findall(t):
        m = m.strip().strip("'\"`,;()")
        if m and m not in BASURA and semilla_valida(m):
            salida.append(m)
    return salida


def github(consulta, token, pagina, reg):
    url = ("https://api.github.com/search/code?q=%s&per_page=50&page=%d"
           % (quote(consulta), pagina))
    try:
        r = transporte.pedir(url, plazo=25,
                             cabeceras={"Accept": "application/vnd.github.text-match+json",
                                        "Authorization": "Bearer " + token,
                                        "X-GitHub-Api-Version": "2022-11-28"})
        if r.codigo != 200:
            reg("github %-26s p%d  estado %d" % (consulta[:26], pagina, r.codigo))
            return []
        j = r.json() or {}
        salida = []
        for it in (j.get("items") or []):
            for tm in (it.get("text_matches") or []):
                salida.extend(extraer(tm.get("fragment")))
        reg("github %-26s p%d  estado 200  %d" % (consulta[:26], pagina, len(salida)))
        return salida
    except Exception as e:
        reg("github %-26s p%d  fallo %s" % (consulta[:26], pagina, str(e)[:50]))
        return []


def gists(pagina, reg):
    url = "https://api.github.com/gists/public?per_page=100&page=%d" % pagina
    try:
        r = transporte.pedir(url, plazo=25,
                             cabeceras={"Accept": "application/vnd.github+json"})
        if r.codigo != 200:
            reg("gists p%d  estado %d" % (pagina, r.codigo))
            return []
        salida = []
        for g in (r.json() or []):
            for nombre, f in (g.get("files") or {}).items():
                if (f.get("size") or 0) > 60000:
                    continue
                if not re.search(r"(wallet|key|secret|mnemonic|seed|\.env|\.json|\.txt)$",
                                 nombre, re.I):
                    continue
                raw = f.get("raw_url")
                if not raw:
                    continue
                try:
                    rr = transporte.pedir(raw, plazo=15)
                    if rr.codigo == 200:
                        salida.extend(extraer(rr.texto))
                except Exception:
                    pass
        reg("gists p%d  estado 200  %d" % (pagina, len(salida)))
        return salida
    except Exception as e:
        reg("gists p%d  fallo %s" % (pagina, str(e)[:50]))
        return []


def cargar_vistos():
    s = set()
    if os.path.isfile(VISTOS):
        with open(VISTOS, encoding="utf-8", errors="ignore") as f:
            for l in f:
                l = l.strip()
                if l:
                    s.add(l)
    return s


def recolectar(paginas, tope, reg=print):
    vistos = cargar_vistos()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    añadidas = 0

    with open(COLA, "a", encoding="utf-8") as cola, \
         open(VISTOS, "a", encoding="utf-8") as marca:

        def meter(lista):
            nonlocal añadidas
            for cand in lista:
                if añadidas >= tope:
                    return
                if cand in vistos:
                    continue
                vistos.add(cand)
                cola.write(cand + "\n")
                marca.write(cand + "\n")
                añadidas += 1
            cola.flush()
            marca.flush()

        if token:
            reg("fuente: busqueda de codigo de GitHub")
            for consulta in CONSULTAS_GH:
                if añadidas >= tope:
                    break
                for pagina in range(1, paginas + 1):
                    if añadidas >= tope:
                        break
                    meter(github(consulta, token, pagina, reg))
                    time.sleep(6.5)
        else:
            reg("SIN TOKEN, fuente: gists publicos")
            for pagina in range(1, min(paginas, 5) + 1):
                if añadidas >= tope:
                    break
                meter(gists(pagina, reg))
                time.sleep(1)

    reg("total añadidas %d" % añadidas)
    return añadidas


def main():
    recolectar(int(arg("--paginas", "2")), int(arg("--max", "300")))
    print("cola en %s" % COLA)


if __name__ == "__main__":
    main()
