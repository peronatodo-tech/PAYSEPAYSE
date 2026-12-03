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
PROGRESO = "/data/progreso.json"
AVISO = float(os.environ.get("AVISO_USD", "1"))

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

SIMBOLO = {"ETH": "ETH", "BSC": "BNB", "POLYGON": "POL", "ARBITRUM": "ETH",
           "BASE": "ETH", "OPTIMISM": "ETH", "TRON": "TRX", "SOL": "SOL"}

REUSAR = 30
CONTADOR = {"evitadas": 0, "consultadas": 0}
_CL = threading.Lock()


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


def p2pkh(clave_hex, net_ver):
    pk = bytes.fromhex(clave_hex)
    pub = comprimir(ekeys.PrivateKey(pk).public_key.to_bytes())
    return base58.b58encode_check(net_ver + hash160(pub)).decode()


def p2wpkh(clave_hex, hrp):
    pk = bytes.fromhex(clave_hex)
    pub = comprimir(ekeys.PrivateKey(pk).public_key.to_bytes())
    return bech32_encode(hrp, [0] + convertbits(hash160(pub), 8, 5))


def direcciones_de(entrada):
    """Devuelve lista de (cadena, direccion, material_para_barrido)."""
    out = []
    entrada = entrada.strip()

    if HEX64.match(entrada):
        clave = entrada.replace("0x", "").lower()
        pk = bytes.fromhex(clave)
        pub = ekeys.PrivateKey(pk).public_key.to_bytes()
        out.append(("BTC", p2pkh(clave, b"\x00"), clave))
        out.append(("BTC-bech32", p2wpkh(clave, "bc"), clave))
        out.append(("LTC", p2pkh(clave, b"\x30"), clave))
        out.append(("LTC-bech32", p2wpkh(clave, "ltc"), clave))
        out.append(("DOGE", p2pkh(clave, b"\x1e"), clave))
        out.append(("BCH", p2pkh(clave, b"\x00"), clave))
        evm = Account.from_key(pk).address
        for red in REDES_EVM:
            out.append((red, evm, clave))
        out.append(("TRON", base58.b58encode_check(b"\x41" + keccak(pub)[12:]).decode(), clave))
        return out

    if WIF.match(entrada):
        bruto = base58.b58decode_check(entrada)
        clave = (bruto[1:33] if bruto[0] in (0x80, 0xef) else bruto[:32]).hex()
        return direcciones_de(clave)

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
                    out.append((etiqueta, a, m))
                except Exception:
                    pass

        try:
            out.append(("LTC-bech32", Bip84.FromSeed(seed, Bip84Coins.LITECOIN)
                        .Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT)
                        .AddressIndex(0).PublicKey().ToAddress(), m))
        except Exception:
            pass

        for etiqueta, coin in (("LTC", Bip44Coins.LITECOIN), ("DOGE", Bip44Coins.DOGECOIN),
                               ("BCH", Bip44Coins.BITCOIN_CASH), ("TRON", Bip44Coins.TRON),
                               ("SOL", Bip44Coins.SOLANA)):
            try:
                out.append((etiqueta, Bip44.FromSeed(seed, coin).Purpose().Coin()
                            .Account(0).Change(Bip44Changes.CHAIN_EXT).AddressIndex(0)
                            .PublicKey().ToAddress(), m))
            except Exception:
                pass

        for i in range(3):
            try:
                a = (Bip44.FromSeed(seed, Bip44Coins.ETHEREUM).Purpose().Coin().Account(0)
                     .Change(Bip44Changes.CHAIN_EXT).AddressIndex(i)
                     .PublicKey().ToAddress())
                for red in REDES_EVM:
                    out.append((red, a, m))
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
        if res and res != "0x":
            try:
                return int(res, 16) / (10 ** decimales)
            except Exception:
                pass
    return 0.0


def saldo_utxo(url, direccion, escala=1e8):
    """Devuelve (saldo, veces_que_recibio)."""
    try:
        r = transporte.pedir(url + direccion, plazo=15)
        if r.codigo == 200:
            j = r.json() or {}
            c = j.get("chain_stats") or {}
            m = j.get("mempool_stats") or {}
            total = (c.get("funded_txo_sum", 0) - c.get("spent_txo_sum", 0)
                     + m.get("funded_txo_sum", 0) - m.get("spent_txo_sum", 0))
            recibidos = c.get("funded_txo_count", 0) + m.get("funded_txo_count", 0)
            return total / escala, recibidos
    except Exception:
        pass
    return 0.0, 0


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
    vistos = set()
    sin_gas = False

    for cadena, direccion, material in lista:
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

        if cadena.startswith("BTC"):
            s, recibidos = saldo_utxo("https://mempool.space/api/address/", direccion)
            if not s:
                s, r2 = saldo_utxo("https://blockstream.info/api/address/", direccion)
                recibidos = max(recibidos, r2)
            valor = s * PRECIOS.get("BTC", 0)
            if s:
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(valor, 2)})

        elif cadena.startswith("LTC"):
            s, recibidos = saldo_utxo("https://litecoinspace.org/api/address/", direccion)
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
            pelada = direccion.split(":")[-1]
            try:
                r = transporte.pedir("https://api.blockchair.com/bitcoin-cash/dashboards/address/"
                                     + pelada, plazo=15)
                j = r.json() or {}
                d = (j.get("data") or {}).get(pelada, {})
                s = (d.get("address") or {}).get("balance", 0) / 1e8
                recibidos = (d.get("address") or {}).get("transaction_count", 0)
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
                v = s * PRECIOS.get(SIMBOLO.get(cadena, "ETH"), 0)
                valor += v
                detalle.append({"cadena": cadena, "direccion": direccion,
                                "cantidad": round(s, 8), "usd": round(v, 2)})
            for simbolo, contrato, dec in TOKENS.get(cadena, []):
                st = saldo_token(cadena, direccion, contrato, dec)
                if st:
                    v = st * PRECIOS.get(simbolo, 1)
                    valor += v
                    detalle.append({"cadena": "%s-%s" % (cadena, simbolo), "direccion": direccion,
                                    "cantidad": round(st, 4), "usd": round(v, 2)})
            if not s and valor > 0:
                sin_gas = True

        cache.guardar(direccion, "dinero" if valor > 0 else "vacia", recibidos, valor)
        total += valor

    mejor = max(detalle, key=lambda x: x["usd"]) if detalle else {}
    return {"entrada": entrada, "usd": round(total, 2),
            "cadena": mejor.get("cadena", ""), "direccion": mejor.get("direccion", ""),
            "sin_gas": sin_gas, "detalle": detalle}


def probar():
    fallos = []
    pk = "0" * 63 + "1"

    def mira(etiqueta, lista, esperado):
        if esperado in lista:
            print("OK     " + etiqueta)
        else:
            print("FALLO  " + etiqueta + "  esperado " + esperado)
            fallos.append(etiqueta)

    d = {}
    for cadena, direccion, material in direcciones_de(pk):
        d.setdefault(cadena, []).append(direccion)
    mira("ETH clave privada", d.get("ETH", []),
         "0x7E5F4552091A69125d5DfCb7b8C2659029395Bdf")
    mira("BTC clave privada", d.get("BTC", []),
         "1BgGZ9tcN4rm9KBzDn7KprQz87SZ26SAMH")

    semilla = " ".join(["abandon"] * 11 + ["about"])
    e = {}
    for cadena, direccion, material in direcciones_de(semilla):
        e.setdefault(cadena, []).append(direccion)
    mira("ETH semilla", e.get("ETH", []),
         "0x9858EfFD232B4033E47d90003D41EC34EcaEda94")
    mira("BTC semilla BIP44", e.get("BTC", []),
         "1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA")
    mira("BTC semilla BIP84", e.get("BTC-bech32", []),
         "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu")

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
    if len(sys.argv) < 2:
        raise SystemExit("uso: validador_crypto.py claves.txt [--hilos 6] [--umbral 0.5]")

    hilos = int(arg("--hilos", "6"))
    umbral = float(arg("--umbral", "0.5"))
    REUSAR = 0 if "--sin-cache" in sys.argv else int(arg("--reusar", "30"))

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
    progreso(0, len(pendientes))
    print("%d pendientes de %d, cache %d filas, reuso %d dias, aviso %s USD"
          % (len(pendientes), len(lineas), cache.total(), REUSAR,
             "%.2f" % AVISO if avisos.activo() else "sin telegram"), flush=True)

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
            print("%d/%d %-16s %-7s %.2f USD %s"
                  % (cont, len(pendientes), r["entrada"][:16], marca, r["usd"],
                     r["direccion"]), flush=True)

    print("consultadas %d, evitadas %d" % (CONTADOR["consultadas"], CONTADOR["evitadas"]))


if __name__ == "__main__":
    main()
