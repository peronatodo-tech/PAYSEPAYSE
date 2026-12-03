#!/usr/bin/env python3
"""Deriva direcciones de claves privadas y semillas, y busca saldo real.

Uso: python3 /app/validador_crypto.py claves.txt [--hilos 8]
Entrada: una por linea. Clave hex de 64, o frase semilla de 12/24 palabras.
"""
import concurrent.futures as cf
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import base58
import transporte
from bech32 import bech32_encode, convertbits
from eth_account import Account
from eth_keys import keys as ekeys
from eth_utils import keccak

SALIDA = "/data/crypto-resultados.jsonl"
BUENAS = "/data/crypto-buenas.txt"

RPC_ETH = ["https://eth.llamarpc.com", "https://rpc.ankr.com/eth",
           "https://cloudflare-eth.com", "https://ethereum.publicnode.com"]
RPC_BSC = ["https://bsc-dataseed.binance.org", "https://bsc.publicnode.com"]
RPC_POLY = ["https://polygon-rpc.com", "https://polygon-bor.publicnode.com"]
BTC = ["https://mempool.space/api/address/", "https://blockstream.info/api/address/"]

HEX64 = re.compile(r"^(?:0x)?[0-9a-fA-F]{64}$")
SEMILLA = re.compile(r"^[a-z]+(?: [a-z]+){11,23}$")


def arg(nombre, defecto=None):
    if nombre in sys.argv:
        try:
            return sys.argv[sys.argv.index(nombre) + 1]
        except IndexError:
            pass
    return defecto


def anotar(r):
    with open(SALIDA, "a", encoding="utf-8") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    if r.get("saldo", 0) > 0:
        with open(BUENAS, "a", encoding="utf-8") as f:
            f.write("%s\t%s\t%s\t%s\n" % (r["entrada"], r["cadena"], r["direccion"], r["saldo"]))
            f.flush()
            os.fsync(f.fileno())


def comprimir(pub64):
    x, y = pub64[:32], pub64[32:]
    return bytes([2 + (y[-1] & 1)]) + x


def hash160(b):
    return hashlib.new("ripemd160", hashlib.sha256(b).digest()).digest()


def direcciones_de(clave_hex):
    pk = bytes.fromhex(clave_hex)
    pub = ekeys.PrivateKey(pk).public_key.to_bytes()
    h = hash160(comprimir(pub))
    salida = {}
    salida["BTC"] = base58.b58encode_check(b"\x00" + h).decode()
    salida["BTC-bech32"] = bech32_encode("bc", [0] + convertbits(h, 8, 5))
    salida["ETH"] = Account.from_key(pk).address
    salida["TRON"] = base58.b58encode_check(b"\x41" + keccak(pub)[12:]).decode()
    return salida


def saldo_evm(rpc, direccion):
    for intento in range(2):
        try:
            r = transporte.pedir(rpc, metodo="POST",
                                  json_body={"jsonrpc": "2.0", "id": 1,
                                             "method": "eth_getBalance",
                                             "params": [direccion, "latest"]}, plazo=15)
            if r.codigo == 200:
                j = r.json() or {}
                return int(j.get("result", "0x0"), 16) / 1e18
        except Exception:
            pass
        time.sleep(0.3)
    return 0.0


def saldo_btc(direccion):
    for base in BTC:
        try:
            r = transporte.pedir(base + direccion, plazo=15)
            if r.codigo == 200:
                j = r.json() or {}
                c = j.get("chain_stats") or {}
                m = j.get("mempool_stats") or {}
                total = (c.get("funded_txo_sum", 0) - c.get("spent_txo_sum", 0)
                         + m.get("funded_txo_sum", 0) - m.get("spent_txo_sum", 0))
                return total / 1e8
        except Exception:
            pass
    return 0.0


def saldo_tron(direccion):
    try:
        r = transporte.pedir("https://api.trongrid.io/v1/accounts/" + direccion, plazo=15)
        if r.codigo == 200:
            j = r.json() or {}
            datos = (j.get("data") or [{}])[0]
            return int(datos.get("balance", 0)) / 1e6
    except Exception:
        pass
    return 0.0


def revisar(entrada):
    entrada = entrada.strip()
    direcciones = {}
    if HEX64.match(entrada):
        clave = entrada.replace("0x", "").lower()
        try:
            direcciones = direcciones_de(clave)
        except Exception as e:
            return {"entrada": entrada, "error": str(e)[:80]}
    elif SEMILLA.match(entrada.lower()):
        clave = entrada.lower()
        for i in range(3):
            try:
                a = Account.from_mnemonic(clave, account_path="m/44'/60'/0'/0/%d" % i).address
                direcciones["ETH-%d" % i] = a
            except Exception:
                break
    else:
        return {"entrada": entrada, "error": "formato desconocido"}

    encontrados = []
    if "BTC" in direcciones:
        encontrados.append(("BTC", direcciones["BTC"], saldo_btc(direcciones["BTC"])))
    if "BTC-bech32" in direcciones:
        encontrados.append(("BTC-bech32", direcciones["BTC-bech32"],
                            saldo_btc(direcciones["BTC-bech32"])))
    if "ETH" in direcciones:
        for cadena, rpcs in (("ETH", RPC_ETH), ("BSC", RPC_BSC), ("POLYGON", RPC_POLY)):
            s = 0.0
            for rpc in rpcs:
                s = saldo_evm(rpc, direcciones["ETH"])
                if s:
                    break
            encontrados.append((cadena, direcciones["ETH"], s))
    if "TRON" in direcciones:
        encontrados.append(("TRON", direcciones["TRON"], saldo_tron(direcciones["TRON"])))

    total = sum(s for _, _, s in encontrados)
    mejor = max(encontrados, key=lambda x: x[2]) if encontrados else ("", "", 0.0)
    return {"entrada": entrada, "cadena": mejor[0], "direccion": mejor[1],
            "saldo": round(total, 8),
            "detalle": [{"cadena": c, "direccion": d, "saldo": round(s, 8)}
                        for c, d, s in encontrados if s > 0]}


def main():
    if len(sys.argv) < 2:
        raise SystemExit("uso: validador_crypto.py claves.txt [--hilos 8]")
    hilos = int(arg("--hilos", "8"))

    with open(sys.argv[1], encoding="utf-8") as f:
        lineas = [l.strip() for l in f if l.strip()]

    hechas = set()
    if os.path.isfile(SALIDA):
        with open(SALIDA, encoding="utf-8") as f:
            for l in f:
                try:
                    hechas.add(json.loads(l)["entrada"])
                except Exception:
                    pass

    pendientes = [l for l in lineas if l not in hechas]
    print("%d pendientes de %d" % (len(pendientes), len(lineas)), flush=True)

    def tarea(e):
        try:
            return revisar(e)
        except Exception as ex:
            return {"entrada": e, "error": str(ex)[:80]}

    with cf.ThreadPoolExecutor(max_workers=hilos) as ex:
        for r in ex.map(tarea, pendientes):
            if r.get("error"):
                anotar({"entrada": r["entrada"], "cadena": "", "direccion": "",
                        "saldo": 0, "error": r["error"],
                        "ts": datetime.now(timezone.utc).isoformat()})
                print("%-22s error %s" % (r["entrada"][:22], r["error"]), flush=True)
                continue
            anotar({**r, "ts": datetime.now(timezone.utc).isoformat()})
            marca = "DINERO" if r["saldo"] > 0 else "vacia"
            print("%-22s %-8s %s %s" % (r["entrada"][:22], marca, r["saldo"], r["direccion"]),
                  flush=True)


if __name__ == "__main__":
    main()
