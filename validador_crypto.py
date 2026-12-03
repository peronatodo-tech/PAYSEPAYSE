#!/usr/bin/env python3
"""Deriva direcciones de claves privadas y semillas, y busca saldo real en USD.

Cubre BTC, LTC, DOGE, BCH, ETH, BSC, Polygon, Arbitrum, Base, Optimism, TRON y SOL.
Comprueba moneda nativa y tokens USDT/USDC/DAI/BUSD.
Usa cache local y avisa por Telegram de los hallazgos.

Uso: python3 /app/validador_crypto.py claves.txt [--hilos 6] [--umbral 0.5]
     python3 /app/validador_crypto.py --sacar [--paginas 2] [--max 300]
     python3 /app/validador_crypto.py --probar
     python3 /app/validador_crypto.py --purgar-cache 90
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

import avisos
import base58
import cache
import transporte
from bech32 import bech32_encode, convertbits
from bip_utils import (Bip39SeedGenerator, Bip44, Bip44Changes, Bip44Coins,
                       Bip49, Bip49Coins, Bip84, Bip84Coins)
from eth_account import Account
from eth_keys import keys as ekeys
from eth_utils import keccak

SALIDA = "/data/crypto-resultados.jsonl"
BUENAS = "/data/crypto-buenas.txt"
SIN_GAS = "/data/crypto-sin-gas.txt"
ERRORES = "/data/crypto-errores.txt"
PROGRESO = "/data/progreso.json"
PRECIOS_F = "/data/precios.json"
AVISO = float(os.environ.get("AVISO_USD", "1"))

HEX64 = re.compile(r"^(?:0x)?[0-9a-fA-F]{64}$")
SEMILLA = re.compile(r"^[a-z]+(?: [a-z]+){11,23}$")
WIF = re.compile(r"^[5KLc][1-9A-HJ-NP-Za-km-z]{50,51}$")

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

# Solo entra si el disco esta vacio y CoinGecko y Coinbase fallan a la vez.
# En cuanto hay una respuesta buena se recalibra sola.
RESERVA = {"BTC": 90000.0, "ETH": 3000.0, "LTC": 100.0, "DOGE": 0.15,
           "BCH": 450.0, "SOL": 150.0, "BNB": 600.0, "POL": 0.35, "TRX": 0.25}

PRECIOS = {}
_PL = threading.Lock()

SIMBOLO = {"ETH": "ETH", "BSC": "BNB", "POLYGON": "POL", "ARBITRUM": "ETH",
           "BASE": "ETH", "OPTIMISM": "ETH", "TRON": "TRX", "SOL": "SOL"}

REUSAR = 30
CONTADOR = {"evitadas": 0, "consultadas": 0, "fallidas": 0}
_CL = threading.Lock()

_AVISADOS = set()
_AL = threading.Lock()
_CARGADOS = False


def arg(nombre, defecto=None):
    if nombre in sys.argv:
        try:
            return sys.argv[sys.argv.index(nombre) + 1]
        except IndexError:
            pass
    return defecto


def sumar(clave, n=1):
    with _CL:
        CONTADOR[clave] = CONTADOR.get(clave, 0) + n


def progreso(hechas, total):
    try:
        with open(PROGRESO, "w", encoding="utf-8") as f:
            json.dump({"hechas": hechas, "total": total, "t": time.time()}, f)
    except Exception:
        pass


def _cargar_precios():
    try:
        with open(PRECIOS_F, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def precios():
    """Disco primero, red solo para lo que falte, reserva al final.
    Nunca devuelve todo a cero y siempre fija _t, asi que no se repite."""
    global PRECIOS
    with _PL:
        if PRECIOS and time.time() - PRECIOS.get("_t", 0) < 300:
            return PRECIOS

    p = {"_t": time.time()}

    for sim, v in _cargar_precios().items():
        if sim == "_t":
            continue
        try:
            v = float(v)
            if v > 0:
                p[sim] = v
        except Exception:
            pass

    faltan = [s for s in IDS_PRECIO if s not in p]
    if faltan:
        try:
            r = transporte.pedir("https://api.coingecko.com/api/v3/simple/price?ids=%s"
                                 "&vs_currencies=usd"
                                 % ",".join(IDS_PRECIO[s] for s in faltan), plazo=6)
            if r.codigo == 200:
                j = r.json() or {}
                for sim in faltan:
                    v = (j.get(IDS_PRECIO[sim]) or {}).get("usd")
                    if v and float(v) > 0:
                        p[sim] = float(v)
        except Exception:
            pass

    faltan = [s for s in ("BTC", "ETH", "LTC", "DOGE", "BCH", "SOL") if s not in p]
    for sim in faltan:
        try:
            r = transporte.pedir("https://api.coinbase.com/v2/prices/%s-USD/spot" % sim,
                                 plazo=6)
            if r.codigo == 200:
                v = ((r.json() or {}).get("data") or {}).get("amount")
                if v and float(v) > 0:
                    p[sim] = float(v)
        except Exception:
            pass

    for sim, v in RESERVA.items():
        p.setdefault(sim, v)

    for fija in ("USDT", "USDC", "DAI", "BUSD"):
        p.setdefault(fija, 1.0)

    with _PL:
        PRECIOS = p
        try:
            with open(PRECIOS_F, "w", encoding="utf-8") as f:
                json.dump({k: v for k, v in p.items() if k != "_t" and v > 0}, f)
        except Exception:
            pass
    return PRECIOS


def _avisados():
    global _CARGADOS
    with _AL:
        if not _CARGADOS:
            try:
                with open(BUENAS, encoding="utf-8", errors="ignore") as f:
                    for l in f:
                        trozos = l.split("\t")
                        if trozos and trozos[0].strip():
                            _AVISADOS.add(trozos[0].strip())
            except Exception:
                pass
            _CARGADOS = True
        return _AVISADOS


def anotar(r):
    with open(SALIDA, "a", encoding="utf-8") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())

    if r.get("error"):
        with open(ERRORES, "a", encoding="utf-8") as f:
            f.write("%s\t%s\n" % (r["entrada"], r["error"]))
            f.flush()
            os.fsync(f.fileno())
        return

    nuevo = False
    with _AL:
        if r["entrada"] not in _avisados():
            _AVISADOS.add(r["entrada"])
            nuevo = True
    if not nuevo:
        return

    if r.get("usd", 0) > 0:
        with open(BUENAS, "a", encoding="utf-8") as f:
            f.write("%s\t%.2f\t%s\t%s\n" % (r["entrada"], r["usd"],
                                            r.get("cadena", ""), r.get("direccion", "")))
            f.flush()
            os.fsync(f.fileno())
    if r.get("sin_gas"):
        with open(SIN_GAS, "a", encoding="utf-8") as f:
            f.write("%s\t%.2f\t%s\t%s\n" % (r["entrada"], r["usd"],
                                            r.get("cadena", ""), r.get("direccion", "")))
            f.flush()
            os.fsync(f.fileno())
    if r.get("usd", 0) >= AVISO:
        avisos.enviar("HALLAZGO %.2f USD\n%s\n%s %s\n%s"
                      % (r["usd"], r["entrada"], r.get("cadena", ""),
                         r.get("direccion", ""),
                         "SIN GAS, no movible tal cual" if r.get("sin_gas") else "movible"))


def comprimir(pub64):
    x, y = pub64[:32], pub64[32:]
    return bytes([2 + (y[-1] & 1)]) + x


def hash160(b):
    return hashlib.new("ripemd160", hashlib.sha256(b).digest()).digest()


def _pub(clave_hex, comprimida):
    pub = ekeys.PrivateKey(bytes.fromhex(clave_hex)).public_key.to_bytes()
    return comprimir(pub) if comprimida else b"\x04" + pub


def p2pkh(clave_hex, net_ver, comprimida=True):
    return base58.b58encode_check(net_ver + hash160(_pub(clave_hex, comprimida))).decode()


def p2wpkh(clave_hex, hrp, comprimida=True):
    return bech32_encode(hrp, [0] + convertbits(hash160(_pub(clave_hex, comprimida)), 8, 5))


def direcciones_de(entrada):
    """Devuelve lista de (cadena, direccion, material, comprimida)."""
    out = []
    entrada = entrada.strip()

    if HEX64.match(entrada):
        clave = entrada.replace("0x", "").lower()
        pk = bytes.fromhex(clave)
        pub = ekeys.PrivateKey(pk).public_key.to_bytes()
        out.append(("BTC", p2pkh(clave, b"\x00", True), clave, True))
        out.append(("BTC-bech32", p2wpkh(clave, "bc", True), clave, True))
        out.append(("LTC", p2pkh(clave, b"\x30", True), clave, True))
        out.append(("LTC-bech32", p2wpkh(clave, "ltc", True), clave, True))
        out.append(("DOGE", p2pkh(clave, b"\x1e", True), clave, True))
        out.append(("BCH", p2pkh(clave, b"\x00", True), clave, True))
        evm = Account.from_key(pk).address
        for red in REDES_EVM:
            out.append((red, evm, clave, True))
        out.append(("TRON", base58.b58encode_check(b"\x41" + keccak(pub)[12:]).decode(),
                    clave, True))
        return out

    if WIF.match(entrada):
        bruto = base58.b58decode_check(entrada)
        comprimida = len(bruto) == 34
        clave = (bruto[1:33] if bruto[0] in (0x80, 0xef) else bruto[:32]).hex()
        pk = bytes.fromhex(clave)
        pub = ekeys.PrivateKey(pk).public_key.to_bytes()
        out.append(("BTC", p2pkh(clave, b"\x00", comprimida), clave, comprimida))
        out.append(("LTC", p2pkh(clave, b"\x30", comprimida), clave, comprimida))
        out.append(("DOGE", p2pkh(clave, b"\x1e", comprimida), clave, comprimida))
        out.append(("BCH", p2pkh(clave, b"\x00", comprimida), clave, comprimida))
        if comprimida:
            out.append(("BTC-bech32", p2wpkh(clave, "bc", True), clave, True))
            out.append(("LTC-bech32", p2wpkh(clave, "ltc", True), clave, True))
        evm = Account.from_key(pk).address
        for red in REDES_EVM:
            out.append((red, evm, clave, comprimida))
        out.append(("TRON",
                    base58.b58encode_check(b"\x41" + keccak(pub)[12:]).decode(),
                    clave, comprimida))
        return out

    if SEMILLA.match(entrada.lower()):
        m = " ".join(entrada.lower().split())
        try:
            seed = Bip39SeedGenerator(m).Generate()
        except Exception:
            return []

        for i in range(3):
            for etiqueta, clase, coin in (("BTC", Bip44, Bip44Coins.BITCOIN),
                                          ("BTC-p2sh", Bip49, Bip49Coins.BITCOIN),
                                          ("BTC-bech32", Bip84, Bip84Coins.BITCOIN)):
                try:
                    a = (clase.FromSeed(seed, coin).Purpose().Coin().Account(0)
                         .Change(Bip44Changes.CHAIN_EXT).AddressIndex(i)
                         .PublicKey().ToAddress())
                    out.append((etiqueta, a, m, True))
                except Exception:
                    pass

        try:
            out.append(("LTC-bech32", Bip84.FromSeed(seed, Bip84Coins.LITECOIN)
                        .Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT)
                        .AddressIndex(0).PublicKey().ToAddress(), m, True))
        except Exception:
            pass

        for etiqueta, coin in (("LTC", Bip44Coins.LITECOIN), ("DOGE", Bip44Coins.DOGECOIN),
                               ("BCH", Bip44Coins.BITCOIN_CASH), ("TRON", Bip44Coins.TRON),
                               ("SOL", Bip44Coins.SOLANA)):
            try:
                out.append((etiqueta, Bip44.FromSeed(seed, coin).Purpose().Coin()
                            .Account(0).Change(Bip44Changes.CHAIN_EXT).AddressIndex(0)
                            .PublicKey().ToAddress(), m, True))
            except Exception:
                pass

        for i in range(3):
            try:
                a = (Bip44.FromSeed(seed, Bip44Coins.ETHEREUM).Purpose().Coin().Account(0)
                     .Change(Bip44Changes.CHAIN_EXT).AddressIndex(i)
                     .PublicKey().ToAddress())
                for red in REDES_EVM:
                    out.append((red, a, m, True))
            except Exception:
                break
        return out

    return []


def llamar(rpc, datos):
    try:
        r = transporte.pedir(rpc, metodo="POST",
                             json_body={"jsonrpc": "2.0", "id": 1,
                                        "method": "eth_call",
                                        "params": [datos, "latest"]}, plazo=8)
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
                                            "params": [direccion, "latest"]}, plazo=8)
            if r.codigo == 200:
                res = (r.json() or {}).get("result")
                if res:
                    return int(res, 16) / 1e18
        except Exception:
            pass
    return None


def saldo_token(red, direccion, contrato, decimales):
    datos = "0x70a08231" + "0" * 24 + direccion.lower().replace("0x", "")
    for rpc in REDES_EVM[red]:
        res = llamar(rpc, {"to": contrato, "data": datos})
        if res and res != "0x":
            try:
                return int(res, 16) / (10 ** decimales)
            except Exception:
                pass
    return None


def saldo_utxo(url, direccion, escala=1e8):
    """Devuelve (saldo, recibidos). saldo None si no hubo respuesta."""
    try:
        r = transporte.pedir(url + direccion, plazo=8)
        if r.codigo == 200:
            j = r.json() or {}
            c = j.get("chain_stats")
            m = j.get("mempool_stats")
            if c is None and m is None:
                return None, 0
            c = c or {}
            m = m or {}
            total = (c.get("funded_txo_sum", 0) - c.get("spent_txo_sum", 0)
                     + m.get("funded_txo_sum", 0) - m.get("spent_txo_sum", 0))
            recibidos = c.get("funded_txo_count", 0) + m.get("funded_txo_count", 0)
            return total / escala, recibidos
    except Exception:
        pass
    return None, 0


def saldo_tron(direccion):
    try:
        r = transporte.pedir("https://api.trongrid.io/v1/accounts/" + direccion, plazo=8)
        if r.codigo == 200:
            d = ((r.json() or {}).get("data") or [{}])[0]
            return int(d.get("balance", 0)) / 1e6
    except Exception:
        pass
    return None


def saldo_sol(direccion):
    try:
        r = transporte.pedir("https://api.mainnet-beta.solana.com", metodo="POST",
                             json_body={"jsonrpc": "2.0", "id": 1,
                                        "method": "getBalance",
                                        "params": [direccion]}, plazo=8)
        if r.codigo == 200:
            v = ((r.json() or {}).get("result") or {}).get("value")
            if v is not None:
                return int(v) / 1e9
    except Exception:
        pass
    return None


def revisar(entrada):
    if not PRECIOS:
        precios()
    try:
        lista = direcciones_de(entrada)
    except Exception as e:
        return {"entrada": entrada, "error": str(e)[:90]}
    if not lista:
        return {"entrada": entrada, "error": "formato desconocido"}

    detalle = []
    total = 0.0
    vistos = set()
    sin_gas = False
    fallo = False

    for cadena, direccion, material, comprimida in lista:
        if (cadena, direccion) in vistos:
            continue
        vistos.add((cadena, direccion))

        estado, _ = cache.consultar(direccion, REUSAR)
        if estado == "vacia":
            sumar("evitadas")
            continue
        sumar("consultadas")

        valor = 0.0
        recibidos = 0
        fallo_aqui = False

        if cadena.startswith("BTC"):
            s, recibidos = saldo_utxo("https://mempool.space/api/address/", direccion)
            if s is None:
                s, r2 = saldo_utxo("https://blockstream.info/api/address/", direccion)
                recibidos = max(recibidos, r2)
            if s is None:
                fallo_aqui = True
                s = 0.0
            valor = s * PRECIOS.get("BTC", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})

        elif cadena.startswith("LTC"):
            s, recibidos = saldo_utxo("https://litecoinspace.org/api/address/", direccion)
            if s is None:
                fallo_aqui = True
                s = 0.0
            valor = s * PRECIOS.get("LTC", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})

        elif cadena == "DOGE":
            try:
                r = transporte.pedir("https://dogechain.info/api/v1/address/balance/"
                                     + direccion, plazo=8)
                s = float((r.json() or {}).get("balance", 0)) if r.codigo == 200 else None
            except Exception:
                s = None
            if s is None:
                fallo_aqui = True
                s = 0.0
            valor = s * PRECIOS.get("DOGE", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})

        elif cadena == "BCH":
            pelada = direccion.split(":")[-1]
            try:
                r = transporte.pedir("https://api.blockchair.com/bitcoin-cash/dashboards"
                                     "/address/" + pelada, plazo=8)
                j = r.json() or {}
                d = (j.get("data") or {}).get(pelada, {})
                if r.codigo == 200 and d:
                    s = (d.get("address") or {}).get("balance", 0) / 1e8
                    recibidos = (d.get("address") or {}).get("transaction_count", 0)
                else:
                    s = None
            except Exception:
                s = None
            if s is None:
                fallo_aqui = True
                s = 0.0
            valor = s * PRECIOS.get("BCH", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})

        elif cadena == "TRON":
            s = saldo_tron(direccion)
            if s is None:
                fallo_aqui = True
                s = 0.0
            valor = s * PRECIOS.get("TRX", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 6), "usd": round(valor, 2)})

        elif cadena == "SOL":
            s = saldo_sol(direccion)
            if s is None:
                fallo_aqui = True
                s = 0.0
            valor = s * PRECIOS.get("SOL", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 6), "usd": round(valor, 2)})

        elif cadena in REDES_EVM:
            s = saldo_nativo(cadena, direccion)
            fallo_nativo = s is None
            if fallo_nativo:
                fallo_aqui = True
                s = 0.0
            if s:
                v = s * PRECIOS.get(SIMBOLO.get(cadena, "ETH"), 0)
                valor += v
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(v, 2)})
            for simbolo, contrato, dec in TOKENS.get(cadena, []):
                st = saldo_token(cadena, direccion, contrato, dec)
                if st is None:
                    fallo_aqui = True
                    continue
                if st:
                    v = st * PRECIOS.get(simbolo, 1)
                    valor += v
                    detalle.append({"cadena": "%s-%s" % (cadena, simbolo),
                                    "direccion": direccion,
                                    "cantidad": round(st, 4), "usd": round(v, 2)})
            if not fallo_nativo and not s and valor > 0:
                sin_gas = True

        if fallo_aqui:
            fallo = True
            sumar("fallidas")
        else:
            cache.guardar(direccion, "dinero" if valor > 0 else "vacia", recibidos, valor)
        total += valor

    mejor = max(detalle, key=lambda x: x["usd"]) if detalle else {}
    return {"entrada": entrada, "usd": round(total, 2),
            "cadena": mejor.get("cadena", ""), "direccion": mejor.get("direccion", ""),
            "sin_gas": sin_gas, "parcial": fallo, "detalle": detalle}


def probar():
    fallos = []
    pk = "0" * 63 + "1"

    def mira(etiqueta, lista, esperado):
        if esperado in lista:
            print("OK     " + etiqueta)
        else:
            print("FALLO  " + etiqueta + "  esperado " + esperado)
            fallos.append(etiqueta)

    def prefijo(etiqueta, lista, cabecera):
        if any(d.startswith(cabecera) for d in lista):
            print("OK     " + etiqueta)
        else:
            print("FALLO  " + etiqueta + "  se esperaba prefijo " + cabecera)
            fallos.append(etiqueta)

    d = {}
    for cadena, direccion, material, _c in direcciones_de(pk):
        d.setdefault(cadena, []).append(direccion)
    mira("ETH clave privada", d.get("ETH", []),
         "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf")
    mira("BTC clave privada", d.get("BTC", []),
         "1BgGZ9tcN4rm9KBzDn7KprQz87SZ26SAMH")

    wif_c = "KwDiBf89QgGbjEhKnhXJuH7LrciVrZi3qYjgd9M7rFU73sVHnoWn"
    wif_u = "5HpHagT65TZzG1PH3CSu63k8DbpvD8s5ip4nEB3kEsreAnchuDf"
    mira("WIF comprimida", [x[1] for x in direcciones_de(wif_c) if x[0] == "BTC"],
         "1BgGZ9tcN4rm9KBzDn7KprQz87SZ26SAMH")
    mira("WIF sin comprimir", [x[1] for x in direcciones_de(wif_u) if x[0] == "BTC"],
         "1EHNa6Q4Jz2uvNExL497mE43ikXhwF6kZm")

    semilla = " ".join(["abandon"] * 11 + ["about"])
    e = {}
    for cadena, direccion, material, _c in direcciones_de(semilla):
        e.setdefault(cadena, []).append(direccion)
    mira("ETH semilla", e.get("ETH", []),
         "0x9858EfFD232B4033E47d90003D41EC34EcaEda94")
    mira("BTC semilla BIP44", e.get("BTC", []),
         "1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA")
    mira("BTC semilla BIP49", e.get("BTC-p2sh", []),
         "37VucYSaXLCAsxYyAPfbSi9eh4iEcbShgf")
    mira("BTC semilla BIP84", e.get("BTC-bech32", []),
         "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu")
    prefijo("LTC bech32 semilla", e.get("LTC-bech32", []), "ltc1q")
    prefijo("DOGE semilla", e.get("DOGE", []), "D")
    prefijo("TRON semilla", e.get("TRON", []), "T")
    if e.get("SOL") and 32 <= len(e["SOL"][0]) <= 44:
        print("OK     SOL semilla")
    else:
        print("FALLO  SOL semilla")
        fallos.append("SOL semilla")

    print()
    if fallos:
        print("RESULTADO: FALLAN -> " + ", ".join(fallos))
        return 1
    print("RESULTADO: TODO CORRECTO")
    return 0


def main():
    global REUSAR
    if "--probar" in sys.argv:
        raise SystemExit(probar())
    if "--sacar" in sys.argv:
        import fuentes
        n = fuentes.recolectar(int(arg("--paginas", "2")), int(arg("--max", "300")))
        print("añadidas %d claves a la cola" % n)
        return
    if "--purgar-cache" in sys.argv:
        n = cache.purgar(int(arg("--purgar-cache", "90")))
        print("purgadas %d filas, quedan %d" % (n, cache.total()))
        return

    archivo = None
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            archivo = a
            break
    if not archivo:
        raise SystemExit("uso: validador_crypto.py claves.txt [--hilos 6] [--umbral 0.5]")

    hilos = int(arg("--hilos", "6"))
    umbral = float(arg("--umbral", "0.5"))
    REUSAR = 0 if "--sin-cache" in sys.argv else int(arg("--reusar", "30"))

    with open(archivo, encoding="utf-8") as f:
        lineas = [l.strip() for l in f if l.strip()]

    hechas = set()
    if os.path.isfile(SALIDA):
        with open(SALIDA, encoding="utf-8") as f:
            for l in f:
                try:
                    d = json.loads(l)
                except Exception:
                    continue
                if d.get("error"):
                    continue
                hechas.add(d["entrada"])

    pendientes = [l for l in lineas if l not in hechas]
    progreso(0, len(pendientes))
    print("%d pendientes de %d, cache %d filas, reuso %d dias, aviso %s USD"
          % (len(pendientes), len(lineas), cache.total(), REUSAR,
             "%.2f" % AVISO if avisos.activo() else "sin telegram"), flush=True)

    precios()
    print("precios %s" % {k: v for k, v in PRECIOS.items() if k != "_t"}, flush=True)

    if not pendientes:
        print("nada que barrer, todas hechas o la cola esta vacia", flush=True)
        return

    def tarea(e):
        try:
            return revisar(e)
        except Exception as ex:
            return {"entrada": e, "error": str(ex)[:90]}

    cont = 0
    with cf.ThreadPoolExecutor(max_workers=hilos) as ex:
        futuros = [ex.submit(tarea, e) for e in pendientes]
        for fut in cf.as_completed(futuros):
            r = fut.result()
            cont += 1
            progreso(cont, len(pendientes))
            if r.get("error"):
                anotar({"entrada": r["entrada"], "usd": 0, "error": r["error"],
                        "ts": datetime.now(timezone.utc).isoformat()})
                print("%d/%d %-16s error %s" % (cont, len(pendientes),
                                                r["entrada"][:16], r["error"]), flush=True)
                continue
            anotar({**r, "ts": datetime.now(timezone.utc).isoformat()})
            marca = "COBRA" if r["usd"] >= umbral else "vacia"
            if r.get("sin_gas"):
                marca = "SIN GAS"
            if r.get("parcial"):
                marca += "?"
            print("%d/%d %-16s %-7s %.2f USD %s"
                  % (cont, len(pendientes), r["entrada"][:16], marca, r["usd"],
                     r["direccion"]), flush=True)

    print("consultadas %d, evitadas %d, fallidas %d"
          % (CONTADOR["consultadas"], CONTADOR["evitadas"], CONTADOR["fallidas"]))


if __name__ == "__main__":
    main()
