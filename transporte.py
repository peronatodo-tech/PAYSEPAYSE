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

ESTADOS = {
    "ok", "challenge_js", "bloqueo_waf", "denegado_s3",
    "vhost_defecto", "netlify", "no_existe", "error_red",
}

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


def _clasificar(r: Any, texto: str) -> str:
    codigo = r.status_code
    cab = {k.lower(): v for k, v in r.headers.items()}
    server = cab.get("server", "").lower()
    via = cab.get("via", "").lower()
    cf = cab.get("cf-mitigated", "").lower()
    retry = cab.get("x-amzn-waf-action", "").lower()

    if codigo == 404:
        return "no_existe"
    if codigo == 403 and ("s3" in server or "amazon" in server) and "accessdenied" in texto.lower():
        return "denegado_s3"
    if "netlify" in server or "netlify" in via:
        return "netlify"
    if codigo in (401, 403) and ("cloudflare" in server or "akamai" in server or cf or retry):
        if "cf_clearance" in _cookies_host(_host(r.url)) or cf == "challenge":
            return "bloqueo_waf"
        return "challenge_js"
    if codigo == 503 and "cloudflare" in server:
        return "challenge_js"
    if codigo in (200, 201, 202, 204, 301, 302, 303, 307, 308, 400, 401, 403,
                  405, 409, 422, 429, 500, 502, 503):
        return "ok"
    if codigo >= 500:
        return "error_red"
    return "ok"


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

    for imp_actual in (imp, None):
        try:
            opciones: dict[str, Any] = {"timeout": plazo, "verify": False}
            if imp_actual:
                opciones["impersonate"] = imp_actual
            with creq.Session(**opciones) as s:
                for k, v in _cookies_host(host).items():
                    s.cookies.set(k, v, domain=host)
                r = s.request(
                    metodo.upper(),
                    url,
                    headers=cab,
                    data=payload if not isinstance(payload, (bytes, str)) else None,
                    content=payload if isinstance(payload, (bytes, str)) else None,
                    json=json_body,
                    allow_redirects=permitir_redirect,
                    proxies={"https": proxy, "http": proxy} if proxy else None,
                )
                _guardar_cookies(host, s.cookies)
                crudo = r.content or b""
                if len(crudo) > MAX_BYTES:
                    crudo = crudo[:MAX_BYTES]
                try:
                    texto = crudo.decode(r.encoding or "utf-8", errors="replace")
                except Exception:
                    texto = crudo.decode("utf-8", errors="replace")
                estado = _clasificar(r, texto)
                ms = int((time.time() - t0) * 1000)
                with _lock:
                    _contadores[host] = _contadores.get(host, 0) + 1
                return Respuesta(estado=estado, codigo=r.status_code, url=str(r.url),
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


def limpiar_cookies(host: str | None = None) -> None:
    with _lock:
        if host:
            _cookies.pop(host.lower(), None)
        else:
            _cookies.clear()


def inyectar_cookies(host: str, cookies: dict[str, str]) -> None:
    with _lock:
        _cookies.setdefault(host.lower(), {}).update(cookies)


def cookies_de(host: str) -> dict[str, str]:
    return _cookies_host(host.lower())
