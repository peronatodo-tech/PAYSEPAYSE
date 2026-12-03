#!/usr/bin/env python3
"""Recolecta claves privadas y semillas de fuentes publicas hacia la cola.

Uso: python3 /app/fuentes.py [--paginas 2] [--max 300]
GITHUB_TOKEN activa la busqueda de codigo de GitHub (opcional).
"""
import html
import os
import re
import sys
import time
from urllib.parse import quote

import transporte

COLA = "/data/cola.txt"
VISTOS = "/data/vistos.txt"

HEX64 = re.compile(r"\b(?:0x)?[0-9a-fA-F]{64}\b")
WIF = re.compile(r"\b[5KLc9][1-9A-HJ-NP-Za-km-z]{50,51}\b")
SEMILLA = re.compile(r"\b[a-z]{3,8}(?: [a-z]{3,8}){11,23}\b")

CONSULTAS = [
    '"privateKey": "0x',
    "PRIVATE_KEY=0x",
    "const privateKey = '0x",
    '"mnemonic": "',
    'mnemonic = "',
    '"secretPhrase": "',
    "abandon abandon abandon abandon",
]

BASURA = {"0" * 64, "0" * 63 + "1", " ".join(["abandon"] * 11 + ["about"])}


def arg(nombre, defecto=None):
    if nombre in sys.argv:
        try:
            return sys.argv[sys.argv.index(nombre) + 1]
        except IndexError:
            pass
    return defecto


def limpiar(fragmento):
    t = re.sub(r"<[^>]+>", " ", fragmento or "")
    t = html.unescape(t)
    t = t.replace("\\n", " ").replace('\\"', '"').replace("\\/", "/").replace("\\u0026", "&")
    return t


def extraer(texto):
    t = limpiar(texto)
    salida = []
    for rx in (HEX64, WIF, SEMILLA):
        for m in rx.findall(t):
            m = m.strip().strip("'\"`,;()")
            if m and m not in BASURA:
                salida.append(m)
    return salida


def grepapp(consulta, pagina):
    url = "https://grep.app/api/search?q=%s&page=%d" % (quote(consulta), pagina)
    try:
        r = transporte.pedir(url, plazo=20)
        if r.codigo != 200:
            return []
        j = r.json() or {}
        salida = []
        for h in ((j.get("hits") or {}).get("hits") or []):
            salida.extend(extraer((h.get("content") or {}).get("snippet")))
        return salida
    except Exception:
        return []


def github(consulta, token, pagina):
    url = ("https://api.github.com/search/code?q=%s&per_page=50&page=%d"
           % (quote(consulta), pagina))
    try:
        r = transporte.pedir(url, plazo=20,
                             cabeceras={"Accept": "application/vnd.github.text-match+json",
                                        "Authorization": "Bearer " + token})
        if r.codigo != 200:
            return []
        j = r.json() or {}
        salida = []
        for it in (j.get("items") or []):
            for tm in (it.get("text_matches") or []):
                salida.extend(extraer(tm.get("fragment")))
        return salida
    except Exception:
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


def recolectar(paginas, tope):
    vistos = cargar_vistos()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    motores = [("grepapp", grepapp)]
    if token:
        motores.append(("github", github))

    añadidas = 0
    revisadas = 0
    with open(COLA, "a", encoding="utf-8") as cola, \
         open(VISTOS, "a", encoding="utf-8") as reg:
        for consulta in CONSULTAS:
            for motor, fn in motores:
                for pagina in range(1, paginas + 1):
                    if añadidas >= tope:
                        return añadidas
                    lote = (fn(consulta, pagina) if motor == "grepapp"
                            else fn(consulta, token, pagina))
                    revisadas += len(lote)
                    for cand in lote:
                        if cand in vistos:
                            continue
                        vistos.add(cand)
                        cola.write(cand + "\n")
                        reg.write(cand + "\n")
                        añadidas += 1
                        if añadidas >= tope:
                            break
                    print("%-10s %-34s p%d  +%d" % (motor, consulta[:34], pagina, añadidas),
                          flush=True)
                    time.sleep(1.2)
    return añadidas


def main():
    tope = int(arg("--max", "300"))
    paginas = int(arg("--paginas", "2"))
    n = recolectar(paginas, tope)
    print("total añadidas %d, cola en %s" % (n, COLA))


if __name__ == "__main__":
    main()
