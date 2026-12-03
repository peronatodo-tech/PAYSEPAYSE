#!/usr/bin/env python3
"""Panel del validador. Lanza descubrir.py y validador.py y muestra el progreso."""
import base64
import hmac
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USUARIO = os.environ.get("APP_USER", "")
CLAVE = os.environ.get("APP_PASS", "")
DATOS = "/data"
LOTE = os.path.join(DATOS, "lote.txt")
SALIDA = os.path.join(DATOS, "psc-resultados.jsonl")
FORMA = os.path.join(DATOS, "psc-endpoint.json")

EST = {"proc": None, "lineas": [], "modo": "", "inicio": 0.0}
LOCK = threading.Lock()

PAGINA = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Validador psc</title>
<style>
*{box-sizing:border-box}body{margin:0;padding:12px;background:#0b0f14;color:#e5e7eb;font:14px/1.5 system-ui}
h1{font-size:18px;margin:0 0 10px}
textarea,input{width:100%;padding:10px;border-radius:8px;border:1px solid #30363d;background:#161b22;color:#e5e7eb;font-size:15px;margin-bottom:8px}
textarea{height:110px;font-family:ui-monospace,monospace;font-size:13px}
button{min-height:44px;padding:10px 14px;border:0;border-radius:8px;background:#238636;color:#fff;font-weight:600;font-size:14px;margin:0 6px 8px 0}
button.alt{background:#1f6feb}button.warn{background:#9e6a03}button.red{background:#da3633}button.gray{background:#30363d}
pre{background:#161b22;padding:10px;border-radius:8px;font-size:12px;white-space:pre-wrap;word-break:break-all;max-height:300px;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:6px;border-bottom:1px solid #21262d;text-align:left}
.ok{color:#3fb950}.no{color:#f85149}.mid{color:#d29922}
</style></head><body>
<h1>Validador paysafecard</h1>
<input id="pin" placeholder="PIN (solo si la tarjeta lo pide)" value="0000">
<textarea id="tarjetas" placeholder="una tarjeta por linea"></textarea>
<button id="b-desc" class="alt">1. Descubrir</button>
<button id="b-ver" class="gray">Ver captura</button>
<button id="b-val" class="alt">2. Validar</button>
<button id="b-parar" class="warn">Parar</button>
<button id="b-desc2" class="red">Descargar</button>
<div id="estado">Listo.</div>
<pre id="log"></pre>
<table><thead><tr><th>Tarjeta</th><th>Estado</th><th>Saldo</th></tr></thead><tbody id="filas"></tbody></table>
<script>
const $=i=>document.getElementById(i);
const api=(u,m,c)=>fetch(u,{method:m||'GET',headers:{'Content-Type':'application/json'},body:c?JSON.stringify(c):null}).then(r=>r.json());
$('b-desc').onclick=async()=>{
 const primera=($('tarjetas').value.trim().split('\\n')[0]||'').trim();
 const d=await api('/api/descubrir','POST',{card:primera});
 $('estado').textContent=d.ok?'Descubriendo...':d.error};
$('b-ver').onclick=()=>window.open('/ver','_blank');
$('b-val').onclick=async()=>{const t=$('tarjetas').value.trim();if(!t)return;const d=await api('/api/validar','POST',{tarjetas:t,pin:$('pin').value||'0000'});$('estado').textContent=d.ok?'Validando...':d.error};
$('b-parar').onclick=async()=>{await api('/api/parar','POST',{});$('estado').textContent='Parando...'};
$('b-desc2').onclick=()=>location.href='/descarga';
const ciclo=async()=>{
 const e=await api('/api/estado');
 $('log').textContent=(e.lineas||[]).join('\\n');
 if(e.modo)$('estado').textContent=e.modo+' | '+(e.corriendo?'en marcha':'terminado')+' | '+e.segundos+'s';
 const r=await api('/api/resultados');
 const tb=$('filas');tb.innerHTML='';
 (r.registros||[]).slice().reverse().forEach(x=>{
  const tr=document.createElement('tr');
  const cls=x.estado==='con_saldo'?'ok':(x.estado==='no_existe'?'no':'mid');
  tr.innerHTML='<td>'+x.card+'</td><td class="'+cls+'">'+x.estado+'</td><td>'+(x.saldo||'')+'</td>';
  tb.appendChild(tr)});
};
setInterval(ciclo,2000);ciclo();
</script></body></html>"""


def lanzar(cmd, modo):
    with LOCK:
        p = EST.get("proc")
        if p and p.poll() is None:
            return False, "ya hay algo en marcha"
        EST["lineas"] = []
        EST["modo"] = modo
        EST["inicio"] = time.time()
        EST["proc"] = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, bufsize=1)

    def leer(proc):
        for linea in proc.stdout:
            with LOCK:
                EST["lineas"].append(linea.rstrip()[:400])
                if len(EST["lineas"]) > 500:
                    EST["lineas"] = EST["lineas"][-500:]
        proc.wait()

    threading.Thread(target=leer, args=(EST["proc"],), daemon=True).start()
    return True, ""


def lineas_resultado(limite=400):
    regs = []
    if os.path.isfile(SALIDA):
        with open(SALIDA, encoding="utf-8") as f:
            for linea in f:
                try:
                    regs.append(json.loads(linea))
                except Exception:
                    pass
    return regs[-limite:]


def texto_resultado():
    filas = []
    for x in lineas_resultado(5000):
        filas.append("%s\t%s\t%s" % (x.get("card", ""), x.get("estado", ""), x.get("saldo") or ""))
    if not filas:
        return "sin resultados aun\n"
    return "\n".join(filas) + "\n"


def texto_captura():
    if not os.path.isfile(FORMA):
        return "sin captura todavia"
    try:
        with open(FORMA, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        return "error leyendo: %s" % e
    trozos = ["captcha: %s" % d.get("captcha")]
    for c in d.get("capturas", []):
        trozos.append("---")
        trozos.append("%s %s" % (c.get("metodo"), c.get("url")))
        trozos.append("cuerpo: %s" % (c.get("cuerpo") or "")[:600])
        trozos.append("estado: %s" % c.get("estado"))
        trozos.append("respuesta: %s" % (c.get("respuesta") or "")[:600])
    return "\n".join(trozos)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _ok(self):
        if not USUARIO:
            return True
        cab = self.headers.get("Authorization", "")
        if not cab.startswith("Basic "):
            return False
        try:
            u, _, p = base64.b64decode(cab[6:]).decode().partition(":")
        except Exception:
            return False
        return hmac.compare_digest(u, USUARIO) and hmac.compare_digest(p, CLAVE)

    def _enviar(self, codigo, cuerpo, tipo="application/json; charset=utf-8", extra=None):
        b = cuerpo.encode() if isinstance(cuerpo, str) else cuerpo
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def _json(self, datos, codigo=200):
        self._enviar(codigo, json.dumps(datos, ensure_ascii=False))

    def _cuerpo(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode())
        except Exception:
            return {}

    def do_GET(self):
        ruta = self.path.split("?")[0]
        if ruta == "/health":
            return self._json({"ok": True})
        if not self._ok():
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="psc"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if ruta == "/":
            return self._enviar(200, PAGINA, "text/html; charset=utf-8")
        if ruta == "/ver":
            return self._enviar(200, texto_captura(), "text/plain; charset=utf-8")
        if ruta == "/api/estado":
            with LOCK:
                p = EST.get("proc")
                corriendo = bool(p and p.poll() is None)
                return self._json({"corriendo": corriendo, "modo": EST["modo"],
                                   "segundos": int(time.time() - EST["inicio"]) if EST["inicio"] else 0,
                                   "lineas": EST["lineas"][-300:]})
        if ruta == "/api/resultados":
            return self._json({"registros": lineas_resultado()})
        if ruta == "/descarga":
            datos = texto_resultado().encode("utf-8")
            return self._enviar(200, datos, "text/plain; charset=utf-8",
                                {"Content-Disposition": 'attachment; filename="psc-resultados.txt"'})
        return self._enviar(404, "no encontrado", "text/plain")

    def do_POST(self):
        if not self._ok():
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="psc"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ruta = self.path.split("?")[0]
        cuerpo = self._cuerpo()
        if ruta == "/api/descubrir":
            cmd = ["python", "-u", "/app/descubrir.py"]
            card = (cuerpo.get("card") or "").strip()
            if card:
                cmd += ["--card", card]
            ok, err = lanzar(cmd, "descubriendo")
            return self._json({"ok": ok, "error": err})
        if ruta == "/api/validar":
            if not os.path.isfile(FORMA):
                return self._json({"ok": False, "error": "primero pulsa 1. Descubrir"})
            tarjetas = [l.strip() for l in (cuerpo.get("tarjetas") or "").splitlines() if l.strip()]
            if not tarjetas:
                return self._json({"ok": False, "error": "sin tarjetas"})
            with open(LOTE, "w", encoding="utf-8") as f:
                f.write("\n".join(tarjetas) + "\n")
            cmd = ["python", "-u", "/app/validador.py", LOTE, "--pin",
                   (cuerpo.get("pin") or "0000").strip()]
            ok, err = lanzar(cmd, "validando")
            return self._json({"ok": ok, "error": err, "total": len(tarjetas)})
        if ruta == "/api/parar":
            with LOCK:
                p = EST.get("proc")
            if p and p.poll() is None:
                p.terminate()
                return self._json({"ok": True})
            return self._json({"ok": False, "error": "nada en marcha"})
        return self._json({"ok": False, "error": "ruta desconocida"}, 404)


if __name__ == "__main__":
    os.makedirs(DATOS, exist_ok=True)
    puerto = int(os.environ.get("PORT", "8080"))
    print("escuchando en", puerto, flush=True)
    ThreadingHTTPServer(("0.0.0.0", puerto), H).serve_forever()
