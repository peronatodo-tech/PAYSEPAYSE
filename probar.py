#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Autocomprobacion de la derivacion con vectores publicos conocidos."""

import sys
import validador_crypto as V

FALLOS = []


def comprobar(etiqueta, obtenido, esperado):
    if obtenido == esperado:
        print("OK     " + etiqueta)
        print("       " + obtenido)
    else:
        print("FALLO  " + etiqueta)
        print("       obtenido: " + obtenido)
        print("       esperado: " + esperado)
        FALLOS.append(etiqueta)


def comprobar_presente(etiqueta, lista, esperado):
    if esperado in lista:
        print("OK     " + etiqueta)
        print("       " + esperado)
    else:
        print("FALLO  " + etiqueta)
        print("       esperado: " + esperado)
        print("       generadas: " + ", ".join(lista[:6]))
        FALLOS.append(etiqueta)


PK = "0000000000000000000000000000000000000000000000000000000000000001"

print("=== Vector 1: clave privada 0x...0001 ===")
d1 = {}
for cadena, direccion, modo in V.direcciones_de(PK):
    d1.setdefault(cadena, []).append(direccion)

comprobar_presente("ETH desde clave privada", d1.get("ETH", []),
                   "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf")
comprobar_presente("BTC desde clave privada", d1.get("BTC", []),
                   "1BgGZ9tcN4rm9KBzDn7KprQz87SZ26SAMH")

SEMILLA = " ".join(["abandon"] * 11 + ["about"])

print()
print("=== Vector 2: semilla BIP39 de prueba ===")
d2 = {}
for cadena, direccion, modo in V.direcciones_de(SEMILLA):
    d2.setdefault(cadena, []).append(direccion)

comprobar_presente("ETH m/44'/60'/0'/0/0", d2.get("ETH", []),
                   "0x9858EfFD232B4033E47d90003D41EC34EcaEda94")
comprobar_presente("BTC m/44'/0'/0'/0/0", d2.get("BTC", []),
                   "1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA")

print()
if FALLOS:
    print("RESULTADO: FALLAN -> " + ", ".join(FALLOS))
    sys.exit(1)

print("RESULTADO: TODO CORRECTO")
