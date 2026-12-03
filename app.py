#!/usr/bin/env python3
"""Panel: validador de claves crypto y de claves de API."""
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
SALIDA = os.path.join(DATOS, "crypto-resultados.jsonl")
BUENAS = os.path.join(DATOS, "crypto-buenas.txt")
ENTRADAS = os.path.join(DATOS, "claves.txt")
SALIDA_CLAVES = os.path.join(DATOS, "claves-resultados.jsonl")

EST = {"proc": None, "lineas": [], "modo": "", "inicio": 0.0}
LOCK = threading.Lock()

PAGINA = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Crypto</title>
<style>
*{box-sizing:border-box}body{margin:0;padding:12px;background:#0b0f14;color:#e5e7eb;font:14px/1.5 system-ui}
h1{font-size:18px;margin:0 0 10px}h2{font-size:13px;color:#58a6ff;margin:16px 0 6px;text-transform:uppercase}
textarea,input,select{width:100%;padding:10px;border-radius:8px;border:1px solid #30363d;background:#161b22;color:#e5e7eb;font-size:15px;margin-bottom:8px}
textarea{height:110px;font-family:ui-monospace,monospace;font-size:12px}
button{min-height:44px;padding:10px 14px;border:0;border-radius:8px;background:#238636;color:#fff;font-weight:600;font-size:14px;margin:0 6px 8px 0}
button.alt{background:#1f6feb}button.warn{background:#9e6a03}button.red{background:#da3633}button.gray{background:#30363d}
pre{background:#161b22;padding:10px;border-radius:8px;font-size:12px;white-space:pre-wrap;word-break:break-all;max-height:240px;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:6px;border-bottom:1px solid #21262d;text-align:left}
.ok{color:#3fb950}.no{color:#f85149}.mid{color:#d29922}
</style></head><body>
<h1>Crypto</h1>
<div id="estado">Listo.</div>
<pre id="log"></pre>

<h2>Claves privadas y semillas</h2>
<textarea id="claves" placeholder="una por linea: hex de 64, WIF, o frase semilla"></textarea>
<input id="umbral" type="number" step="0.1" value="0.5" placeholder="umbral USD">
<button id="b-val" class="alt">Validar</button>
<button id="b-plan" class="gray">Plan de barrido</button>
<button id="b-parar" class="warn">Parar</button>
<button id="b-desc" class="red">Descargar</button>
<table><thead><tr><th>Entrada</th><th>USD</th><th>Cadena</th><th>Direccion</th></tr></thead><tbody id="filas"></tbody></table>

<h2>Claves de API</h2>
<select id="tipo">
<option value="auto">auto</option><option value="stripe">stripe</option>
<option value="discord">discord</option><option value="coingate">coingate</option>
<option value="openai">openai</option><option value="binance">binance</option>
<option value="bybit">bybit</option>
</select>
<textarea id="api" placeholder="una por linea"></textarea>
<button id="b-api" class="alt">Validar claves API</button>
<button id="b-desc2" class="red">Descargar API</button>
<table><thead><tr><th>Entrada</th><th>Tipo</th><th>Estado</th><th>Detalle</th></tr></thead><tbody id="filas2"></tbody></table>

<script>
const $=i=>document.getElementById(i);
const api=(u,m,c)=>fetch(u,{method:m||'GET',headers:{'Content-Type':'application/json'},body:c?JSON.stringify(c):null}).then(r=>r.json());
$('b-val').onclick=async()=>{const t=$('claves').value.trim();if(!t)return;const d=await api('/api/crypto','POST',{entradas:t,umbral:$('umbral').value||'0.5'});$('estado').textContent=d.ok?'Validando...':d.error};
$('b-plan').onclick=()=>window.open('/plan','_blank');
$('b-parar').onclick=async()=>{await api('/api/parar','POST',{});$('estado').textContent='Parando...'};
$('b-desc').onclick=()=>location.href='/descarga';
$('b-desc2').onclick=()=>location.href='/api.txt';
$('b-api').onclick=async()=>{const t=$('api').value.trim();if(!t)return;const d=await api('/api/claves','POST',{entradas:t,tipo:$('tipo').value});$('estado').textContent=d.ok?'Validando claves API...':d.error};
const ciclo=async()=>{
 const e=await api('/api/estado');
 $('log').textContent=(e.lineas||[]).join('\\n');
 if(e.modo)$('estado').textContent=e.modo+' | '+(e.corriendo?'en marcha':'terminado')+' | '+e.segundos+'s';
 const r=await api('/api/resultados');
 const tb=$('filas');tb.innerHTML='';
 (r.registros||[]).filter(x=>x.usd>0).slice().reverse().forEach(x=>{
  const tr=document.createElement('tr');
  tr.innerHTML='<td>'+String(x.entrada).slice(0,20)+'</td><td class="ok">'+x.usd+'</td><td>'+x.cadena+'</td><td>'+x.direccion+'</td>';
  tb.appendChild(tr)});
 const r2=await api('/api/claves-resultados');
 const tb2=$('filas2');tb2.innerHTML='';
 (r2.registros||[]).slice().reverse().forEach(x=>{
  const tr=document.createElement('tr');
  const cls=x.estado==='con_dinero'?'ok':(x.estado==='invalida'?'no':'mid');
  tr.innerHTML='<td>'+String(x.entrada).slice(0,22)+'</td><td>'+(x.tipo||'')+'</td><td class="'+cls+'">'+x.estado+'</td><td>'+(x.detalle||'')+'</td>';
  tb2.appendChild(tr)});
};
setInterval(ciclo,2500);ciclo();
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


def leer_jsonl(ruta, limite=400):
    regs = []
    if os.path.isfile(ruta):
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                try:
                    regs.append(json.loads(linea))
                except Exception:
                    pass
    return regs[-limite:]


def texto_crypto():
    filas = []
    for x in leer_jsonl(SALIDA, 5000):
        if x.get("usd", 0) > 0:
            filas.append("%s\t%.2f\t%s\t%s" % (x["entrada"], x["usd"],
                                               x.get("cadena", ""), x.get("direccion", "")))
    return "\n".join(filas) + "\n" if filas else "sin dinero aun\n"


def texto_api():
    filas = []
    for x in leer_jsonl(SALIDA_CLAVES, 5000):
        filas.append("%s\t%s\t%s\t%s" % (x.get("entrada", ""), x.get("tipo", ""),
                                         x.get("estado", ""), x.get("detalle") or ""))
    return "\n".join(filas) + "\n" if filas else "sin resultados aun\n"


def texto_plan():
    trozos = ["PLAN DE BARRIDO", ""]
    for x in leer_jsonl(SALIDA, 5000):
        if x.get("usd", 0) <= 0:
            continue
        trozos.append("=== %.2f USD ===" % x["usd"])
        trozos.append("clave: " + x["entrada"])
        for d in x.get("detalle", []):
            trozos.append("  %s %s en %s (%.2f USD)" % (d["cantidad"], d["cadena"],
                                                        d["direccion"], d["usd"]))
        trozos.append("  EVM: importar en MetaMask y enviar a tu direccion")
        trozos.append("  BTC/LTC/DOGE: importar la WIF en Electrum y enviar")
        trozos.append("")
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
            self.send_header("WWW-Authenticate", 'Basic realm="crypto"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if ruta == "/":
            return self._enviar(200, PAGINA, "text/html; charset=utf-8")
        if ruta == "/plan":
            return self._enviar(200, texto_plan(), "text/plain; charset=utf-8")
        if ruta == "/api/estado":
            with LOCK:
                p = EST.get("proc")
                corriendo = bool(p and p.poll() is None)
                return self._json({"corriendo": corriendo, "modo": EST["modo"],
                                   "segundos": int(time.time() - EST["inicio"]) if EST["inicio"] else 0,
                                   "lineas": EST["lineas"][-300:]})
        if ruta == "/api/resultados":
            return self._json({"registros": leer_jsonl(SALIDA)})
        if ruta == "/api/claves-resultados":
            return self._json({"registros": leer_jsonl(SALIDA_CLAVES)})
        if ruta == "/descarga":
            return self._enviar(200, texto_crypto().encode(), "text/plain; charset=utf-8",
                                {"Content-Disposition": 'attachment; filename="crypto-buenas.txt"'})
        if ruta == "/api.txt":
            return self._enviar(200, texto_api().encode(), "text/plain; charset=utf-8",
                                {"Content-Disposition": 'attachment; filename="claves-api.txt"'})
        return self._enviar(404, "no encontrado", "text/plain")

    def do_POST(self):
        if not self._ok():
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="crypto"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ruta = self.path.split("?")[0]
        cuerpo = self._cuerpo()
        if ruta == "/api/crypto":
            entradas = [l.strip() for l in (cuerpo.get("entradas") or "").splitlines() if l.strip()]
            if not entradas:
                return self._json({"ok": False, "error": "sin entradas"})
            with open(LOTE, "w", encoding="utf-8") as f:
                f.write("\n".join(entradas) + "\n")
            cmd = ["python", "-u", "/app/validador_crypto.py", LOTE,
                   "--umbral", (cuerpo.get("umbral") or "0.5").strip()]
            ok, err = lanzar(cmd, "validando crypto")
            return self._json({"ok": ok, "error": err, "total": len(entradas)})
        if ruta == "/api/claves":
            entradas = [l.strip() for l in (cuerpo.get("entradas") or "").splitlines() if l.strip()]
            if not entradas:
                return self._json({"ok": False, "error": "sin entradas"})
            with open(ENTRADAS, "w", encoding="utf-8") as f:
                f.write("\n".join(entradas) + "\n")
            cmd = ["python", "-u", "/app/validador_claves.py", ENTRADAS,
                   "--tipo", (cuerpo.get("tipo") or "auto").strip()]
            ok, err = lanzar(cmd, "validando claves API")
            return self._json({"ok": ok, "error": err, "total": len(entradas)})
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
