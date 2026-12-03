#!/usr/bin/env python3
"""Deriva direcciones de claves privadas y semillas, y busca saldo real en USD.

Uso: python3 /app/validador_crypto.py claves.txt [--hilos 6] [--umbral 0.5]
     python3 /app/validador_crypto.py --probar
     python3 /app/validador_crypto.py --sacar [--paginas 2] [--max 300]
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
from urllib.parse import urlparse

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
CLAVE_BC = os.environ.get("BLOCKCHAIR_KEY", "").strip()

HEX64 = re.compile(r"^(?:0x)?[0-9a-fA-F]{64}$")
SEMILLA = re.compile(r"^[a-z]+(?: [a-z]+){11,23}$")
WIF = re.compile(r"^[5KLc][1-9A-HJ-NP-Za-km-z]{50,51}$")

UTXO_SC = {"BTC": "BTC", "BTC-bech32": "BTC", "LTC": "LTC", "LTC-bech32": "LTC",
           "DOGE": "DOGE"}
UTXO_BC = {"BTC": "btc", "BTC-bech32": "btc", "LTC": "ltc", "LTC-bech32": "ltc",
           "DOGE": "doge"}

RPC = {"ETH": "https://ethereum-rpc.publicnode.com",
       "BSC": "https://bsc-rpc.publicnode.com",
       "SOL": "https://solana-rpc.publicnode.com"}

TOKENS = {
    "ETH": [("USDT", "0xdAC17F958D2ee523a2206206994597C13D831ec7", 6),
            ("USDC", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", 6),
            ("DAI", "0x6B175474E89094C44Da98b954EedeAC495271d0F", 18)],
    "BSC": [("USDT", "0x55d398326f99059fF775485246999027B3197955", 18),
            ("BUSD", "0xe9e7CEA3DedcA5984780Bafc599bD69ADd087D56", 18)],
}

RESERVA = {"BTC": 90000.0, "ETH": 3000.0, "LTC": 100.0, "DOGE": 0.15,
           "BCH": 450.0, "SOL": 150.0, "BNB": 600.0}
IDS_PRECIO = ("BTC", "LTC", "DOGE", "BCH", "ETH", "SOL")

SIMBOLO = {"ETH": "ETH", "BSC": "BNB", "SOL": "SOL"}

PRECIOS = {}
_PL = threading.Lock()

REUSAR = 30
CONTADOR = {"evitadas": 0, "consultadas": 0, "fallidas": 0}
_CL = threading.Lock()

_MUERTOS = {}
_ML = threading.Lock()
TOPE_FALLOS = 6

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


def vivo(host):
    with _ML:
        return _MUERTOS.get(host, 0) < TOPE_FALLOS


def anota_fallo(host):
    with _ML:
        _MUERTOS[host] = _MUERTOS.get(host, 0) + 1
        if _MUERTOS[host] == TOPE_FALLOS:
            print("host caido, se deja de usar: %s" % host, flush=True)


def anota_bien(host):
    with _ML:
        if _MUERTOS.get(host):
            _MUERTOS[host] = 0


def pedir_cadena(url, host, metodo="GET", json_body=None, plazo=5):
    if not vivo(host):
        return None
    r = transporte.pedir(url, metodo=metodo, json_body=json_body,
                         plazo=plazo, intentos=1)
    if r.codigo == 200:
        anota_bien(host)
        return r
    anota_fallo(host)
    return None


def _cargar_precios():
    try:
        with open(PRECIOS_F, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def precios():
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

    for sim in [s for s in IDS_PRECIO if s not in p]:
        r = pedir_cadena("https://api.coinbase.com/v2/prices/%s-USD/spot" % sim,
                         "api.coinbase.com", plazo=6)
        if r is not None:
            v = ((r.json() or {}).get("data") or {}).get("amount")
            if v and float(v) > 0:
                p[sim] = float(v)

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
                        t = l.split("\t")
                        if t and t[0].strip():
                            _AVISADOS.add(t[0].strip())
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

    with _AL:
        if r["entrada"] in _avisados():
            return
        _AVISADOS.add(r["entrada"])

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
        for red in RPC:
            if red != "SOL":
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
        for red in RPC:
            if red != "SOL":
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
                for red in RPC:
                    if red != "SOL":
                        out.append((red, a, m, True))
            except Exception:
                break
        return out

    return []


def saldo_utxo(cadena, direccion):
    r = pedir_cadena("https://sochain.com/api/v3/balance/%s/%s"
                     % (UTXO_SC[cadena], direccion), "sochain.com")
    if r is not None:
        j = r.json() or {}
        d = j.get("data") or {}
        if j.get("status") == "success" and d:
            try:
                return (float(d.get("confirmed", 0)) + float(d.get("unconfirmed", 0)), 0)
            except Exception:
                pass
    r = pedir_cadena("https://api.blockcypher.com/v1/%s/main/addrs/%s/balance"
                     % (UTXO_BC[cadena], direccion), "api.blockcypher.com")
    if r is not None:
        j = r.json() or {}
        if j.get("final_balance") is not None:
            return int(j["final_balance"]) / 1e8, int(j.get("final_n_tx") or 0)
    return None, 0


def saldo_bch(direccion):
    if not CLAVE_BC:
        return None, 0
    pelada = direccion.split(":")[-1]
    r = pedir_cadena("https://api.blockchair.com/bitcoin-cash/dashboards/address/%s?key=%s"
                     % (pelada, CLAVE_BC), "api.blockchair.com")
    if r is None:
        return None, 0
    j = r.json() or {}
    d = (j.get("data") or {}).get(pelada) or {}
    a = d.get("address") or {}
    if not a:
        return None, 0
    return a.get("balance", 0) / 1e8, a.get("transaction_count", 0)


def rpc(red, metodo, params):
    url = RPC[red]
    r = pedir_cadena(url, urlparse(url).hostname, metodo="POST",
                     json_body={"jsonrpc": "2.0", "id": 1,
                                "method": metodo, "params": params})
    if r is None:
        return None
    return r.json()


def saldo_nativo(red, direccion):
    j = rpc(red, "eth_getBalance", [direccion, "latest"])
    if j and j.get("result"):
        try:
            return int(j["result"], 16) / 1e18
        except Exception:
            pass
    if red == "ETH":
        r = pedir_cadena("https://api.blockcypher.com/v1/eth/main/addrs/%s/balance"
                         % direccion, "api.blockcypher.com")
        if r is not None:
            j = r.json() or {}
            if j.get("final_balance") is not None:
                return int(j["final_balance"]) / 1e18
    return None


def saldo_token(red, direccion, contrato, decimales):
    datos = "0x70a08231" + "0" * 24 + direccion.lower().replace("0x", "")
    j = rpc(red, "eth_call", [{"to": contrato, "data": datos}, "latest"])
    if not j:
        return None
    res = j.get("result")
    if res and res != "0x":
        try:
            return int(res, 16) / (10 ** decimales)
        except Exception:
            pass
    return None


def saldo_tron(direccion):
    r = pedir_cadena("https://api.trongrid.io/v1/accounts/" + direccion, "api.trongrid.io")
    if r is None:
        return None
    d = ((r.json() or {}).get("data") or [{}])[0]
    return int(d.get("balance", 0)) / 1e6


def saldo_sol(direccion):
    j = rpc("SOL", "getBalance", [direccion])
    if not j:
        return None
    v = (j.get("result") or {}).get("value")
    if v is None:
        return None
    return int(v) / 1e9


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
        if cadena == "BCH" and not CLAVE_BC:
            continue

        estado, _ = cache.consultar(direccion, REUSAR)
        if estado == "vacia":
            sumar("evitadas")
            continue
        sumar("consultadas")

        valor = 0.0
        recibidos = 0
        fallo_aqui = False
        s = None

        if cadena in UTXO_SC:
            s, recibidos = saldo_utxo(cadena, direccion)
            if s is None:
                fallo_aqui = True
                s = 0.0
            if s:
                precio = PRECIOS.get("BTC" if cadena.startswith("BTC") else
                                     "LTC" if cadena.startswith("LTC") else "DOGE", 0)
                valor = s * precio
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})

        elif cadena == "BCH":
            s, recibidos = saldo_bch(direccion)
            if s is None:
                fallo_aqui = True
                s = 0.0
            if s:
                valor = s * PRECIOS.get("BCH", 0)
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})

        elif cadena == "TRON":
            s = saldo_tron(direccion)
            if s is None:
                fallo_aqui = True
                s = 0.0
            if s:
                valor = s * PRECIOS.get("TRX", 0)
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 6), "usd": round(valor, 2)})

        elif cadena == "SOL":
            s = saldo_sol(direccion)
            if s is None:
                fallo_aqui = True
                s = 0.0
            if s:
                valor = s * PRECIOS.get("SOL", 0)
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 6), "usd": round(valor, 2)})

        if cadena in RPC:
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
    for c, a, m, _x in direcciones_de(pk):
        d.setdefault(c, []).append(a)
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
    for c, a, m, _x in direcciones_de(semilla):
        e.setdefault(c, []).append(a)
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
        print("añadidas %d" % fuentes.recolectar(int(arg("--paginas", "2")),
                                                int(arg("--max", "300"))))
        return
    if "--purgar-cache" in sys.argv:
        n = cache.purgar(int(arg("--purgar-cache", "90")))
        print("purgadas %d, quedan %d" % (n, cache.total()))
        return

    archivo = None
    for a in sys.argv[1:]:
        if not a.startswith("-"):
            archivo = a
            break
    if not archivo:
        raise SystemExit("uso: validador_crypto.py claves.txt [--hilos 6]")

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
                if not d.get("error"):
                    hechas.add(d["entrada"])

    pendientes = [l for l in lineas if l not in hechas]
    progreso(0, len(pendientes))
    print("%d pendientes de %d, cache %d filas, BCH %s"
          % (len(pendientes), len(lineas), cache.total(),
             "activo" if CLAVE_BC else "apagado sin clave"), flush=True)

    precios()
    print("precios %s" % {k: v for k, v in PRECIOS.items() if k != "_t"}, flush=True)

    if not pendientes:
        print("nada que barrer", flush=True)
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
