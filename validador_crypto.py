#!/usr/bin/env python3
"""Deriva direcciones de claves y semillas, y valora el saldo real en USD.

Cubre BTC, LTC, DOGE, BCH, ETH, BSC, Polygon, Arbitrum, Base, Optimism, TRON y SOL.
Comprueba moneda nativa y tokens USDT/USDC/DAI/BUSD.

Uso: python3 /app/validador_crypto.py claves.txt [--hilos 6] [--umbral 0.5]
Entrada: clave hex de 64, WIF, o frase semilla de 12/24 palabras.
"""
import concurrent.futures as cf
import hashlib
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone

import base58
import transporte
from bip_utils import (Bip39SeedGenerator, Bip44, Bip44Changes, Bip44Coins,
                       Bip49, Bip49Coins, Bip84, Bip84Coins, WifDecoder)
from eth_account import Account
from eth_keys import keys as ekeys
from eth_utils import keccak

SALIDA = "/data/crypto-resultados.jsonl"
BUENAS = "/data/crypto-buenas.txt"

HEX64 = re.compile(r"^(?:0x)?[0-9a-fA-F]{64}$")
SEMILLA = re.compile(r"^[a-z]+(?: [a-z]+){11,23}$")
WIF = re.compile(r"^[5KLc9][1-9A-HJ-NP-Za-km-z]{50,51}$")

REDES_EVM = {
    "ETH": ["https://eth.llamarpc.com", "https://ethereum.publicnode.com",
            "https://cloudflare-eth.com"],
    "BSC": ["https://bsc-dataseed.binance.org", "https://bsc.publicnode.com"],
    "POLYGON": ["https://polygon-rpc.com", "https://polygon-bor.publicnode.com"],
    "ARBITRUM": ["https://arb1.arbitrum.io/rpc"],
    "BASE": ["https://mainnet.base.org"],
    "OPTIMISM": ["https://mainnet.optimism.io"],
}

TOKENS = {
    "ETH": [("USDT", "0xdAC17F958D2ee523a2206206994597C13D831ec7", 6),
            ("USDC", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", 6),
            ("DAI", "0x6B175474E89094C44Da98b954EedeAC495271d0F", 18)],
    "BSC": [("USDT", "0x55d398326f99059fF775485246999027B3197955", 18),
            ("BUSD", "0xe9e7CEA3DedcA5984780Bafc599bD69ADd087D56", 18)],
    "POLYGON": [("USDT", "0xc2132D05D31c914a87C6611C10748AEb04B58e8F", 6),
                ("USDC", "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174", 6)],
    "ARBITRUM": [("USDC", "0xaf88d065e77c8cC2239327C5EDb3A432268e5831", 6)],
    "BASE": [("USDC", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", 6)],
}

IDS_PRECIO = {"BTC": "bitcoin", "LTC": "litecoin", "DOGE": "dogecoin",
              "BCH": "bitcoin-cash", "ETH": "ethereum", "BNB": "binancecoin",
              "POL": "matic-network", "TRX": "tron", "SOL": "solana",
              "USDT": "tether", "USDC": "usd-coin", "DAI": "dai", "BUSD": "binance-usd"}

PRECIOS = {}
_PL = threading.Lock()


def arg(nombre, defecto=None):
    if nombre in sys.argv:
        try:
            return sys.argv[sys.argv.index(nombre) + 1]
        except IndexError:
            pass
    return defecto


def precios():
    with _PL:
        if PRECIOS and time.time() - PRECIOS.get("_t", 0) < 300:
            return PRECIOS
    ids = ",".join(IDS_PRECIO.values())
    p = {"_t": time.time()}
    try:
        r = transporte.pedir("https://api.coingecko.com/api/v3/simple/price?ids=%s"
                             "&vs_currencies=usd" % ids, plazo=20)
        if r.codigo == 200:
            j = r.json() or {}
            for sim, ident in IDS_PRECIO.items():
                v = (j.get(ident) or {}).get("usd")
                if v:
                    p[sim] = float(v)
    except Exception:
        pass
    with _PL:
        if len(p) > 1:
            PRECIOS.clear()
            PRECIOS.update(p)
        return PRECIOS


def anotar(r):
    with open(SALIDA, "a", encoding="utf-8") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    if r.get("usd", 0) > 0:
        with open(BUENAS, "a", encoding="utf-8") as f:
            f.write("%s\t%.2f\t%s\t%s\n" % (r["entrada"], r["usd"],
                                            r.get("cadena", ""), r.get("direccion", "")))
            f.flush()
            os.fsync(f.fileno())


def btc_like(clave_hex, net_ver):
    pk = bytes.fromhex(clave_hex)
    pub = ekeys.PrivateKey(pk).public_key.to_bytes()
    x, y = pub[:32], pub[32:]
    comp = bytes([2 + (y[-1] & 1)]) + x
    h = hashlib.new("ripemd160", hashlib.sha256(comp).digest()).digest()
    return base58.b58encode_check(net_ver + h).decode()


def direcciones_de(entrada):
    """Devuelve lista de (cadena, direccion, material_para_barrido)."""
    out = []
    if HEX64.match(entrada):
        clave = entrada.replace("0x", "").lower()
        pk = bytes.fromhex(clave)
        pub = ekeys.PrivateKey(pk).public_key.to_bytes()
        out.append(("BTC", btc_like(clave, b"\x00"), clave))
        out.append(("LTC", btc_like(clave, b"\x30"), clave))
        out.append(("DOGE", btc_like(clave, b"\x1e"), clave))
        out.append(("BCH", btc_like(clave, b"\x00"), clave))
        evm = Account.from_key(pk).address
        for red in REDES_EVM:
            out.append((red, evm, clave))
        out.append(("TRON", base58.b58encode_check(b"\x41" + keccak(pub)[12:]).decode(), clave))
        return out

    if WIF.match(entrada):
        dec = WifDecoder.Decode(entrada)
        clave = dec.KeyObject().Raw().hex()
        return direcciones_de(clave)

    if SEMILLA.match(entrada.lower()):
        m = entrada.lower()
        seed = Bip39SeedGenerator(m).Generate()
        out.append(("BTC", Bip84.FromSeed(seed, Bip84Coins.BITCOIN)
                    .Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT)
                    .AddressIndex(0).PublicKey().ToAddress(), "seed"))
        out.append(("BTC-p2sh", Bip49.FromSeed(seed, Bip49Coins.BITCOIN)
                    .Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT)
                    .AddressIndex(0).PublicKey().ToAddress(), "seed"))
        for cadena, coin in (("LTC", Bip44Coins.LITECOIN), ("DOGE", Bip44Coins.DOGECOIN),
                             ("BCH", Bip44Coins.BITCOIN_CASH), ("TRON", Bip44Coins.TRON),
                             ("SOL", Bip44Coins.SOLANA)):
            try:
                out.append((cadena, Bip44.FromSeed(seed, coin)
                            .Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT)
                            .AddressIndex(0).PublicKey().ToAddress(), "seed"))
            except Exception:
                pass
        for i in range(3):
            try:
                a = Bip44.FromSeed(seed, Bip44Coins.ETHEREUM).Purpose().Coin() \
                    .Account(0).Change(Bip44Changes.CHAIN_EXT).AddressIndex(i).PublicKey().ToAddress()
                for red in REDES_EVM:
                    out.append((red, a, "seed"))
            except Exception:
                break
        return out

    return []


def llamar(rpc, datos):
    try:
        r = transporte.pedir(rpc, metodo="POST",
                              json_body={"jsonrpc": "2.0", "id": 1,
                                         "method": "eth_call",
                                         "params": [datos, "latest"]}, plazo=15)
        if r.codigo == 200:
            return (r.json() or {}).get("result")
    except Exception:
        pass
    return None


def saldo_nativo(red, direccion):
    for rpc in REDES_EVM[red]:
        try:
            r = transporte.pedir(rpc, metodo="POST",
                                  json_body={"jsonrpc": "2.0", "id": 1,
                                             "method": "eth_getBalance",
                                             "params": [direccion, "latest"]}, plazo=15)
            if r.codigo == 200:
                return int((r.json() or {}).get("result", "0x0"), 16) / 1e18
        except Exception:
            pass
    return 0.0


def saldo_token(red, direccion, contrato, decimales):
    datos = "0x70a08231" + "0" * 24 + direccion.lower().replace("0x", "")
    for rpc in REDES_EVM[red]:
        res = llamar(rpc, {"to": contrato, "data": datos})
        if res:
            try:
                return int(res, 16) / (10 ** decimales)
            except Exception:
                pass
    return 0.0


def saldo_utxo(url, direccion, escala=1e8):
    try:
        r = transporte.pedir(url + direccion, plazo=15)
        if r.codigo == 200:
            j = r.json() or {}
            c = j.get("chain_stats") or {}
            m = j.get("mempool_stats") or {}
            total = (c.get("funded_txo_sum", 0) - c.get("spent_txo_sum", 0)
                     + m.get("funded_txo_sum", 0) - m.get("spent_txo_sum", 0))
            return total / escala
    except Exception:
        pass
    return 0.0


def saldo_tron(direccion):
    try:
        r = transporte.pedir("https://api.trongrid.io/v1/accounts/" + direccion, plazo=15)
        if r.codigo == 200:
            d = ((r.json() or {}).get("data") or [{}])[0]
            return int(d.get("balance", 0)) / 1e6
    except Exception:
        pass
    return 0.0


def saldo_sol(direccion):
    try:
        r = transporte.pedir("https://api.mainnet-beta.solana.com", metodo="POST",
                              json_body={"jsonrpc": "2.0", "id": 1,
                                         "method": "getBalance",
                                         "params": [direccion]}, plazo=15)
        if r.codigo == 200:
            return int((r.json() or {}).get("result", {}).get("value", 0)) / 1e9
    except Exception:
        pass
    return 0.0


SIMBOLO = {"ETH": "ETH", "BSC": "BNB", "POLYGON": "POL", "ARBITRUM": "ETH",
           "BASE": "ETH", "OPTIMISM": "ETH", "TRON": "TRX", "SOL": "SOL"}


def revisar(entrada):
    precios()
    try:
        lista = direcciones_de(entrada)
    except Exception as e:
        return {"entrada": entrada, "error": str(e)[:90]}
    if not lista:
        return {"entrada": entrada, "error": "formato desconocido"}

    detalle = []
    total = 0.0

    for cadena, direccion, material in lista:
        valor = 0.0
        if cadena in ("BTC", "BTC-p2sh"):
            s = saldo_utxo("https://mempool.space/api/address/", direccion)
            if not s:
                s = saldo_utxo("https://blockstream.info/api/address/", direccion)
            valor = s * PRECIOS.get("BTC", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})
        elif cadena == "LTC":
            s = saldo_utxo("https://litecoinspace.org/api/address/", direccion)
            valor = s * PRECIOS.get("LTC", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})
        elif cadena == "DOGE":
            try:
                r = transporte.pedir("https://dogechain.info/api/v1/address/balance/" + direccion,
                                     plazo=15)
                s = float((r.json() or {}).get("balance", 0)) if r.codigo == 200 else 0.0
            except Exception:
                s = 0.0
            valor = s * PRECIOS.get("DOGE", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})
        elif cadena == "BCH":
            try:
                r = transporte.pedir("https://api.blockchair.com/bitcoin-cash/dashboards/address/"
                                     + direccion, plazo=15)
                j = r.json() or {}
                d = (j.get("data") or {}).get(direccion, {})
                s = (d.get("address") or {}).get("balance", 0) / 1e8
            except Exception:
                s = 0.0
            valor = s * PRECIOS.get("BCH", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})
        elif cadena == "TRON":
            s = saldo_tron(direccion)
            valor = s * PRECIOS.get("TRX", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 6), "usd": round(valor, 2)})
        elif cadena == "SOL":
            s = saldo_sol(direccion)
            valor = s * PRECIOS.get("SOL", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 6), "usd": round(valor, 2)})
        elif cadena in REDES_EVM:
            s = saldo_nativo(cadena, direccion)
            if s:
                valor += s * PRECIOS.get(SIMBOLO.get(cadena, "ETH"), 0)
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8),
                                "usd": round(s * PRECIOS.get(SIMBOLO.get(cadena, "ETH"), 0), 2)})
            for simbolo, contrato, dec in TOKENS.get(cadena, []):
                st = saldo_token(cadena, direccion, contrato, dec)
                if st:
                    v = st * PRECIOS.get(simbolo, 1)
                    valor += v
                    detalle.append({"cadena": "%s-%s" % (cadena, simbolo), "direccion": direccion,
                                    "cantidad": round(st, 4), "usd": round(v, 2)})
        total += valor

    mejor = max(detalle, key=lambda x: x["usd"]) if detalle else {}
    return {"entrada": entrada, "usd": round(total, 2),
            "cadena": mejor.get("cadena", ""), "direccion": mejor.get("direccion", ""),
            "detalle": detalle}


def main():
    if len(sys.argv) < 2:
        raise SystemExit("uso: validador_crypto.py claves.txt [--hilos 6] [--umbral 0.5]")
    hilos = int(arg("--hilos", "6"))
    umbral = float(arg("--umbral", "0.5"))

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
            return {"entrada": e, "error": str(ex)[:90]}

    with cf.ThreadPoolExecutor(max_workers=hilos) as ex:
        for r in ex.map(tarea, pendientes):
            if r.get("error"):
                anotar({"entrada": r["entrada"], "usd": 0, "error": r["error"],
                        "ts": datetime.now(timezone.utc).isoformat()})
                print("%-22s error %s" % (r["entrada"][:22], r["error"]), flush=True)
                continue
            anotar({**r, "ts": datetime.now(timezone.utc).isoformat()})
            if r["usd"] >= umbral:
                print("%-22s COBRA %.2f USD %s %s" % (r["entrada"][:22], r["usd"],
                                                      r["cadena"], r["direccion"]), flush=True)


if __name__ == "__main__":
    main()
