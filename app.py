#!/usr/bin/env python3
"""Panel web: recoger claves de internet y barrer saldos."""
import base64
import hmac
import json
import os
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USUARIO = os.environ.get("APP_USER", "")
CLAVE = os.environ.get("APP_PASS", "")
DATOS = "/data"
COLA = os.path.join(DATOS, "cola.txt")
ENTRADAS = os.path.join(DATOS, "claves.txt")
BUENAS = os.path.join(DATOS, "crypto-buenas.txt")
SINGAS = os.path.join(DATOS, "crypto-sin-gas.txt")
ERRORES = os.path.join(DATOS, "crypto-errores.txt")
TODO = os.path.join(DATOS, "crypto-resultados.jsonl")
PROG = os.path.join(DATOS, "progreso.json")

EST = {"proc": None, "modo": "", "inicio": 0.0}
LOG = deque(maxlen=600)
LOCK = threading.Lock()

PAGINA = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Validador crypto</title>
<style>
*{box-sizing:border-box}
body{margin:0;padding:12px;background:#0b0f14;color:#e5e7eb;font:15px/1.5 system-ui}
h1{font-size:17px;margin:0 0 12px}
h2{font-size:12px;color:#58a6ff;margin:18px 0 6px;text-transform:uppercase;letter-spacing:.06em}
textarea{width:100%;height:110px;padding:10px;border-radius:8px;border:1px solid #30363d;
background:#161b22;color:#e5e7eb;font:13px ui-monospace,monospace}
input{width:72px;padding:8px;border-radius:8px;border:1px solid #30363d;background:#161b22;color:#e5e7eb}
button{min-height:46px;padding:10px 16px;border:0;border-radius:8px;background:#238636;
color:#fff;font-weight:600;font-size:15px;margin:8px 6px 0 0}
button.alt{background:#1f6feb}button.warn{background:#9e6a03}button.rojo{background:#b62324}
pre{background:#010409;border:1px solid #30363d;border-radius:8px;padding:10px;
font:12px ui-monospace,monospace;white-space:pre-wrap;word-break:break-word;
max-height:300px;overflow:auto;margin:6px 0}
a{color:#58a6ff;font-size:13px;display:block;padding:6px 0}
.fila{display:flex;gap:8px;align-items:center;font-size:13px;color:#9ca3af;flex-wrap:wrap}
.caja{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:10px;margin:6px 0}
.barra{height:14px;background:#161b22;border:1px solid #30363d;border-radius:7px;overflow:hidden}
.lleno{height:100%;width:0;background:#238636;transition:width .4s}
#pct{font:600 13px ui-monospace,monospace;color:#58a6ff}
#aviso{display:none;background:#4a1d1d;border:1px solid #b62324;border-radius:8px;
padding:8px;font-size:13px;margin:8px 0}
</style></head><body>
<h1>Validador crypto</h1>
<div id="aviso">APP_PASS vacia: el panel esta abierto a quien tenga la URL.</div>

<h2>1. Recoger de internet</h2>
<div class="fila">Maximo <input id="max" value="60"> paginas <input id="pag" value="2"></div>
<button class="alt" onclick="sacar()">Recoger claves</button>

<h2>2. Claves a mano (opcional)</h2>
<textarea id="ent" placeholder="Una clave o semilla por linea. Si lo dejas vacio se usa la cola."></textarea>
<button onclick="barrer(1)">Barrer estas</button>
<button class="alt" onclick="barrer(0)">Barrer la cola</button>
<button class="warn" onclick="probar()">Probar vectores</button>

<h2>3. Avance</h2>
<div class="caja">
<div class="fila"><span id="pct">0%</span><span id="cuenta">0 / 0</span><span id="resta"></span></div>
<div class="barra" style="margin-top:8px"><div class="lleno" id="lleno"></div></div>
</div>
<pre id="log">parado</pre>
<button class="rojo" onclick="parar()">Parar</button>
<button class="warn" onclick="purgar()">Purgar cache</button>

<h2>4. Hallazgos</h2>
<pre id="res">sin resultados</pre>

<h2>5. Descargas</h2>
<a href="/api/descargar/buenas">Con dinero (txt)</a>
<a href="/api/descargar/singas">Sin gas (txt)</a>
<a href="/api/descargar/errores">Errores (txt)</a>
<a href="/api/descargar/cola">Cola recogida (txt)</a>
<a href="/api/descargar/todo">Todo el detalle (jsonl)</a>

<script>
const $=s=>document.querySelector(s);
async function pedir(u,d){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify(d||{})});return r.json()}
async function sacar(){const j=await pedir('/api/sacar',{max:+$('#max').value,paginas:+$('#pag').value});
if(!j.ok)alert(j.error);refresca()}
async function barrer(usarCola){const j=await pedir('/api/barrer',{entradas:$('#ent').value,cola:!usarCola});
if(!j.ok)alert(j.error);refresca()}
async function probar(){const j=await pedir('/api/probar');if(!j.ok)alert(j.error);refresca()}
async function parar(){await pedir('/api/parar');refresca()}
async function purgar(){const j=await pedir('/api/purgar');alert(j.mensaje||j.error)}
async function refresca(){
 const r=await fetch('/api/estado');const j=await r.json();
 if(j.abierto)$('#aviso').style.display='block';
 $('#log').textContent=(j.log||[]).join('\\n')||'parado';
 if(j.modo)$('#log').textContent='EN MARCHA: '+j.modo+'\\n'+$('#log').textContent;
 const p=j.prog||{};const h=p.hechas||0,t=p.total||0;
 const pc=t?Math.round(h*100/t):0;
 $('#lleno').style.width=pc+'%';$('#pct').textContent=pc+'%';
 $('#cuenta').textContent=h+' / '+t;
 if(h&&t&&p.t){const ritmo=h/((Date.now()/1000)-p.t+1);const falta=(t-h)/ritmo;
  $('#resta').textContent=falta>0?'quedan ~'+Math.ceil(falta/60)+' min':'';}
 const q=await fetch('/api/hallazgos');$('#res').textContent=await q.text();
}
setInterval(refresca,2000);refresca();
</script></body></html>"""


def _json(h, obj, cod=200):
    b = json.dumps(obj).encode()
    h.send_response(cod)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(b)))
    h.end_headers()
    h.wfile.write(b)


def _texto(h, cuerpo, tipo="text/plain; charset=utf-8", cod=200):
    b = (cuerpo or "sin resultados aun").encode("utf-8", "ignore")
    h.send_response(cod)
    h.send_header("Content-Type", tipo)
    h.send_header("Content-Length", str(len(b)))
    h.end_headers()
    h.wfile.write(b)


def _descarga(h, ruta, nombre):
    t = ""
    if os.path.isfile(ruta):
        with open(ruta, encoding="utf-8", errors="ignore") as f:
            t = f.read()
    if not t.strip():
        t = "sin resultados aun\n"
    b = t.encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "text/plain; charset=utf-8")
    h.send_header("Content-Disposition", 'attachment; filename="%s"' % nombre)
    h.send_header("Content-Length", str(len(b)))
    h.end_headers()
    h.wfile.write(b)


def _leer(pr):
    try:
        for linea in pr.stdout:
            LOG.append(linea.rstrip()[:400])
    except Exception:
        pass
    pr.wait()
    LOG.append("== fin, codigo %s ==" % pr.returncode)
    with LOCK:
        EST["modo"] = ""


def lanzar(cmd, modo):
    with LOCK:
        p = EST.get("proc")
        if p and p.poll() is None:
            return False, "ya hay algo en marcha"
        LOG.clear()
        LOG.append("== %s ==" % modo)
        EST["modo"] = modo
        EST["inicio"] = time.time()
        try:
            pr = subprocess.Popen(cmd, cwd="/app", stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, bufsize=1)
        except Exception as e:
            EST["modo"] = ""
            return False, str(e)[:120]
        EST["proc"] = pr
    threading.Thread(target=_leer, args=(pr,), daemon=True).start()
    return True, ""


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    PUBLICAS = ("/salud", "/health")

    def log_message(self, *a):
        pass

    def _auth(self):
        if not USUARIO or not CLAVE:
            return True
        c = self.headers.get("Authorization") or ""
        if not c.startswith("Basic "):
            return False
        try:
            u, _, p = base64.b64decode(c[6:]).decode().partition(":")
        except Exception:
            return False
        return hmac.compare_digest(u, USUARIO) and hmac.compare_digest(p, CLAVE)

    def _cuerpo(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def do_GET(self):
        ruta = self.path.split("?")[0]
        if ruta not in self.PUBLICAS and not self._auth():
            b = b"clave"
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="validador"')
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        if ruta in ("/salud", "/health"):
            return _texto(self, "ok")
        if ruta == "/":
            return _texto(self, PAGINA, "text/html; charset=utf-8")
        if ruta == "/api/estado":
            prog = {}
            if os.path.isfile(PROG):
                try:
                    with open(PROG, encoding="utf-8") as f:
                        prog = json.load(f)
                except Exception:
                    prog = {}
            with LOCK:
                return _json(self, {"modo": EST.get("modo", ""), "prog": prog,
                                    "abierto": not (USUARIO and CLAVE),
                                    "log": list(LOG)[-150:]})
        if ruta == "/api/hallazgos":
            t = ""
            if os.path.isfile(BUENAS):
                with open(BUENAS, encoding="utf-8", errors="ignore") as f:
                    t = "".join(f.readlines()[-40:])
            return _texto(self, t)
        if ruta == "/api/descargar/buenas":
            return _descarga(self, BUENAS, "con-dinero.txt")
        if ruta == "/api/descargar/singas":
            return _descarga(self, SINGAS, "sin-gas.txt")
        if ruta == "/api/descargar/errores":
            return _descarga(self, ERRORES, "errores.txt")
        if ruta == "/api/descargar/cola":
            return _descarga(self, COLA, "cola.txt")
        if ruta == "/api/descargar/todo":
            return _descarga(self, TODO, "detalle.jsonl")
        return _json(self, {"error": "404"}, 404)

    def do_POST(self):
        if not self._auth():
            return _json(self, {"ok": False, "error": "clave"}, 401)
        ruta = self.path.split("?")[0]
        d = self._cuerpo()

        if ruta == "/api/sacar":
            tope = max(1, min(int(d.get("max") or 60), 600))
            pags = max(1, min(int(d.get("paginas") or 2), 5))
            ok, err = lanzar(["python", "-u", "/app/validador_crypto.py", "--sacar",
                              "--max", str(tope), "--paginas", str(pags)],
                             "recogiendo claves")
            return _json(self, {"ok": ok, "error": err})

        if ruta == "/api/barrer":
            if d.get("cola"):
                archivo = COLA
                if not os.path.isfile(archivo):
                    return _json(self, {"ok": False,
                                        "error": "la cola esta vacia, recoge primero"})
            else:
                lineas = [l.strip() for l in (d.get("entradas") or "").splitlines() if l.strip()]
                if not lineas:
                    return _json(self, {"ok": False, "error": "sin claves"})
                with open(ENTRADAS, "w", encoding="utf-8") as f:
                    f.write("\n".join(lineas) + "\n")
                archivo = ENTRADAS
            ok, err = lanzar(["python", "-u", "/app/validador_crypto.py", archivo,
                              "--hilos", "4"], "barriendo saldos")
            return _json(self, {"ok": ok, "error": err})

        if ruta == "/api/probar":
            ok, err = lanzar(["python", "-u", "/app/validador_crypto.py", "--probar"],
                             "probando vectores")
            return _json(self, {"ok": ok, "error": err})

        if ruta == "/api/parar":
            with LOCK:
                p = EST.get("proc")
            if p and p.poll() is None:
                p.terminate()
                return _json(self, {"ok": True})
            return _json(self, {"ok": False, "error": "nada en marcha"})

        if ruta == "/api/purgar":
            import cache
            n = cache.purgar(0)
            return _json(self, {"ok": True, "mensaje": "purgadas %d" % n})

        return _json(self, {"ok": False, "error": "ruta desconocida"}, 404)


if __name__ == "__main__":
    os.makedirs(DATOS, exist_ok=True)
    if not (USUARIO and CLAVE):
        print("AVISO: APP_USER o APP_PASS vacios, el panel queda abierto", flush=True)
    puerto = int(os.environ.get("PORT", "8080"))
    print("escuchando en", puerto, flush=True)
    ThreadingHTTPServer(("0.0.0.0", puerto), H).serve_forever()
