"""Capa unica de transporte HTTP. Nunca requests. curl_cffi con impersonate rotativo."""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import urllib3
from curl_cffi import requests as creq

urllib3.disable_warnings()

IMPERSONATES = [
    "chrome124", "chrome123", "chrome120", "chrome119", "chrome116",
    "chrome110", "chrome107", "chrome104", "chrome101", "chrome100",
    "edge101", "edge99", "safari17_0", "safari15_5",
]

PLAZO = 30
MAX_BYTES = 8 * 1024 * 1024

_lock = threading.Lock()
_cookies: dict[str, dict[str, str]] = {}
_contadores: dict[str, int] = {}
_ultimo_impersonate: dict[str, str] = {}


@dataclass
class Respuesta:
    estado: str
    codigo: int
    url: str
    cabeceras: dict[str, str] = field(default_factory=dict)
    cuerpo: bytes = b""
    texto: str = ""
    ms: int = 0
    impersonate: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.estado == "ok"

    def json(self) -> Any:
        import json
        try:
            return json.loads(self.texto)
        except Exception:
            return None


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def _elegir_impersonate(host: str) -> str:
    with _lock:
        prev = _ultimo_impersonate.get(host)
        opciones = [i for i in IMPERSONATES if i != prev] or IMPERSONATES
        elegido = random.choice(opciones)
        _ultimo_impersonate[host] = elegido
        return elegido


def _cookies_host(host: str) -> dict[str, str]:
    with _lock:
        return dict(_cookies.get(host, {}))


def _guardar_cookies(host: str, jar: Any) -> None:
    if not host:
        return
    try:
        nuevas = {c.name: c.value for c in jar.jar}
    except Exception:
        try:
            nuevas = dict(jar)
        except Exception:
            return
    with _lock:
        _cookies.setdefault(host, {}).update(nuevas)


def pedir(
    url: str,
    metodo: str = "GET",
    cabeceras: dict[str, str] | None = None,
    cuerpo: bytes | str | None = None,
    json_body: Any = None,
    datos: dict[str, str] | None = None,
    permitir_redirect: bool = True,
    plazo: int = PLAZO,
    impersonate: str | None = None,
    proxy: str | None = None,
    intentos: int = 2,
) -> Respuesta:
    host = _host(url)
    imp = impersonate or _elegir_impersonate(host)
    cab = {
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        "User-Agent": "",
    }
    if cabeceras:
        cab.update(cabeceras)

    payload: Any = None
    if json_body is not None:
        payload = json_body
        cab.setdefault("Content-Type", "application/json")
    elif datos is not None:
        payload = datos
    elif cuerpo is not None:
        payload = cuerpo

    t0 = time.time()
    ultimo = ""

    for n, imp_actual in enumerate((imp, None)):
        if n >= intentos:
            break
        try:
            with creq.Session() as s:
                for k, v in _cookies_host(host).items():
                    s.cookies.set(k, v, domain=host)
                extra: dict[str, Any] = {
                    "timeout": plazo,
                    "verify": False,
                    "allow_redirects": permitir_redirect,
                }
                if imp_actual:
                    extra["impersonate"] = imp_actual
                if json_body is not None:
                    extra["json"] = json_body
                elif payload is not None:
                    extra["data"] = payload
                if proxy:
                    extra["proxies"] = {"https": proxy, "http": proxy}
                r = s.request(metodo.upper(), url, headers=cab, **extra)
                _guardar_cookies(host, s.cookies)
                crudo = r.content or b""
                if len(crudo) > MAX_BYTES:
                    crudo = crudo[:MAX_BYTES]
                try:
                    texto = crudo.decode(r.encoding or "utf-8", errors="replace")
                except Exception:
                    texto = crudo.decode("utf-8", errors="replace")
                codigo = r.status_code
                estado = "ok" if codigo < 500 else "error_red"
                if codigo == 404:
                    estado = "no_existe"
                ms = int((time.time() - t0) * 1000)
                with _lock:
                    _contadores[host] = _contadores.get(host, 0) + 1
                return Respuesta(estado=estado, codigo=codigo, url=str(r.url),
                                 cabeceras={k: v for k, v in r.headers.items()},
                                 cuerpo=crudo, texto=texto, ms=ms,
                                 impersonate=imp_actual or "")
        except Exception as e:
            ultimo = "%s: %s" % (type(e).__name__, e)

    ms = int((time.time() - t0) * 1000)
    with _lock:
        _contadores[host] = _contadores.get(host, 0) + 1
    return Respuesta(estado="error_red", codigo=0, url=url, ms=ms,
                     impersonate=imp, error=ultimo[:300])


def peticiones_host(host: str) -> int:
    with _lock:
        return _contadores.get(host.lower(), 0)
