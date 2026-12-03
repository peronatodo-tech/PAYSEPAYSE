#!/usr/bin/env python3
"""Recolecta claves privadas y semillas de fuentes publicas hacia la cola.

Uso: python3 /app/fuentes.py [--paginas 2] [--max 300]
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
    "privateKey",
    "PRIVATE_KEY",
    "secretPhrase",
    "mnemonic",
    "abandon abandon abandon abandon",
]

BASURA = {"0" * 64, "0" * 63 + "1", " ".join(["abandon"] * 11 + ["about"])}
CAB = {"Accept": "application/json", "Referer": "https://grep.app/"}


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
    return t.replace("\\n", " ").replace('\\"', '"').replace("\\/", "/")


def extraer(texto):
    t = limpiar(texto)
    salida = []
    for rx in (HEX64, WIF, SEMILLA):
        for m in rx.findall(t):
            m = m.strip().strip("'\"`,;()")
            if m and m not in BASURA:
                salida.append(m)
    return salida


def grepapp(consulta, pagina, reg):
    url = "https://grep.app/api/search?q=%s&page=%d" % (quote(consulta), pagina)
    for intento in range(3):
        try:
            r = transporte.pedir(url, plazo=20, cabeceras=CAB)
            if r.codigo == 200:
                j = r.json() or {}
                salida = []
                for h in ((j.get("hits") or {}).get("hits") or []):
                    salida.extend(extraer((h.get("content") or {}).get("snippet")))
                reg("grepapp %-22s p%d  estado 200  %d" % (consulta[:22], pagina, len(salida)))
                return salida
            reg("grepapp %-22s p%d  estado %d" % (consulta[:22], pagina, r.codigo))
            if r.codigo in (403, 429):
                time.sleep(3 + intento * 3)
                continue
            return []
        except Exception as e:
            reg("grepapp %-22s p%d  fallo %s" % (consulta[:22], pagina, str(e)[:60]))
            time.sleep(2)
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
                if (f.get("size") or 0) > 80000:
                    continue
                if not re.search(r"\.(txt|json|env|js|ts|py|md|ya?ml)$", nombre, re.I):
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
        reg("gists  p%d  estado 200  %d" % (pagina, len(salida)))
        return salida
    except Exception as e:
        reg("gists  p%d  fallo %s" % (pagina, str(e)[:60]))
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

        for consulta in CONSULTAS:
            for pagina in range(1, paginas + 1):
                if añadidas >= tope:
                    break
                meter(grepapp(consulta, pagina, reg))
                time.sleep(1.5)

        if añadidas == 0:
            reg("grep.app sin resultados, probando gists")
            for pagina in range(1, 4):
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
