#!/usr/bin/env python3
"""Cache local de direcciones ya consultadas.

Evita repetir consultas a direcciones que ya sabemos vacias.
El dinero se reconsulta siempre; lo vacio caduca solo.
"""
import os
import sqlite3
import threading
import time

RUTA = "/data/cache.db"
_L = threading.RLock()
_C = None


def _con():
    global _C
    with _L:
        if _C is None:
            os.makedirs(os.path.dirname(RUTA), exist_ok=True)
            _C = sqlite3.connect(RUTA, check_same_thread=False, timeout=30)
            _C.execute("PRAGMA journal_mode=WAL")
            _C.execute("PRAGMA synchronous=NORMAL")
            _C.execute("""CREATE TABLE IF NOT EXISTS dir (
                            direccion TEXT PRIMARY KEY,
                            estado TEXT NOT NULL,
                            funded INTEGER DEFAULT 0,
                            usd REAL DEFAULT 0,
                            ts REAL NOT NULL)""")
            _C.execute("CREATE INDEX IF NOT EXISTS i_ts ON dir(ts)")
            _C.commit()
        return _C


def consultar(direccion, dias):
    """Devuelve (estado, funded). estado None significa que hay que consultar."""
    if dias <= 0:
        return None, 0
    try:
        with _L:
            f = _con().execute("SELECT estado, funded, ts FROM dir WHERE direccion=?",
                               (direccion,)).fetchone()
        if not f:
            return None, 0
        estado, funded, ts = f
        if estado == "dinero":
            return None, funded
        ttl = dias * 86400
        if not funded:
            ttl *= 4
        if time.time() - ts < ttl:
            return estado, funded
        return None, funded
    except Exception:
        return None, 0


def guardar(direccion, estado, funded=0, usd=0.0):
    try:
        with _L:
            c = _con()
            c.execute("INSERT INTO dir(direccion, estado, funded, usd, ts) VALUES(?,?,?,?,?) "
                      "ON CONFLICT(direccion) DO UPDATE SET estado=excluded.estado, "
                      "funded=excluded.funded, usd=excluded.usd, ts=excluded.ts",
                      (direccion, estado, int(funded or 0), float(usd or 0), time.time()))
            c.commit()
    except Exception:
        pass


def purgar(dias):
    try:
        with _L:
            c = _con()
            n = c.execute("DELETE FROM dir WHERE ts < ?",
                          (time.time() - dias * 86400,)).rowcount
            c.commit()
        return n
    except Exception:
        return 0


def total():
    try:
        with _L:
            return _con().execute("SELECT COUNT(*) FROM dir").fetchone()[0]
    except Exception:
        return 0
