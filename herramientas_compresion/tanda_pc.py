"""tanda_pc.py - Tanda de peliculas en la PC de escritorio (RTX), pausada si juega Dota."""
import json, os, re, shlex, shutil, socket, subprocess, sys, threading, time, unicodedata
from pathlib import Path
import psutil

BASE = Path(r"C:\Users\lmigu\AppData\Local\peliculas_pc")
MIS_PELIS = [("arana2", "El hombre araña 2 (2004)"), ("coco", "Coco (2017)"), ("arana3", "El hombre araña 3 (2007)")]
# Ruta exacta: buscar por parecido tomaba la primera pelicula de El hombre araña en vez de la segunda.
RUTAS = {"El hombre araña 2 (2004)": "peliculas/El hombre araña 2 (2004)/El hombre araña 2 (2004).mkv",
         "Coco (2017)": "peliculas/Coco (2017)/Coco (2017).mkv",
         "El hombre araña 3 (2007)": "peliculas/El hombre araña 3 (2007)/El hombre araña 3 (2007).mkv"}
POLL_DOTA, ESPERA_DOTA, MIN_LIBRE = 3.0, 120, 60 * 10**9
_REAL_POPEN = subprocess.Popen
_HERE = Path(__file__).resolve().parent
for _p in (_HERE, Path(r"C:\Users\lmigu\SynologyDrive\12.NUBES\_AGENTES_CENTRAL\herramientas"),
           Path(r"C:\Users\lmigu\SynologyDrive\_AGENTES_CENTRAL\herramientas")):
    if _p.exists() and str(_p) not in sys.path: sys.path.insert(0, str(_p))
import regulador_pc

class DotaActivo(Exception): pass
_lock, _dota_ev, _vig_fin = threading.Lock(), threading.Event(), threading.Event()
ACTIVOS = {}  # {pid: create_time} solo procesos lanzados por este programa
dota_fn = regulador_pc.dota_abierto

def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

def cargar_tanda():
    shim = BASE / ".shim" / "Temp" / "pelis8"; shim.mkdir(parents=True, exist_ok=True)
    stubs = [{"ruta": r + "x.mkv", "tam": 1, "dur": 1} for r in (
        "peliculas/Ne Zha (2019)/", "peliculas/Deadpool (2016)/", "peliculas/¡Marcianos al ataque! (1996)/",
        "peliculas/Quiero Matar a mi Jefe 2 (2014)/", "peliculas/Duna (2021)/", "peliculas/El regreso del Jedi (1983)/")]
    tmp = shim / f"lista.{os.getpid()}.tmp"; tmp.write_text(json.dumps(stubs), encoding="utf-8")
    try: os.replace(tmp, shim / "lista.json")
    except OSError: tmp.unlink(missing_ok=True)  # otra copia la esta leyendo: ya existe
    old_la, old_av = os.environ.get("LOCALAPPDATA"), sys.argv[:]
    try:
        os.environ["LOCALAPPDATA"] = str(BASE / ".shim"); sys.argv = [sys.argv[0]]
        import tanda as mod
    finally:
        if old_la is None: os.environ.pop("LOCALAPPDATA", None)
        else: os.environ["LOCALAPPDATA"] = old_la
        sys.argv = old_av
    return mod

tanda = cargar_tanda()
PELIS_PORTATIL = list(tanda.PELIS)
tanda.tope = lambda m: min(m["tam"] * .6, m["tam"] - 4e9, 12e9)  # regla de la tanda 2

def _buscar_plan():
    cands = [os.environ.get("PLAN_COMPRESION", ""), str(_HERE.parent / "PLAN_COMPRESION.md"), str(tanda.PLAN),
             r"C:\Users\lmigu\SynologyDrive\NAS\PLAN_COMPRESION.md",
             r"C:\Users\lmigu\SynologyDrive\12.NUBES\NAS\PLAN_COMPRESION.md"]
    for c in cands:
        if c and Path(c).exists(): return Path(c)
    return tanda.PLAN

def avance_pc(quien, t=""):
    BASE.mkdir(parents=True, exist_ok=True)
    msg = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{quien}] {t}\n"
    tmp = BASE / "avance.tmp"; tmp.write_text(msg, encoding="utf-8"); os.replace(tmp, BASE / "avance.txt")

def matar_propios():
    with _lock: items = list(ACTIVOS.items()); ACTIVOS.clear()
    objetivos = []
    for pid, t0 in items:
        try:
            p = psutil.Process(pid)
            if abs(p.create_time() - t0) < 0.05: objetivos.extend(p.children(recursive=True) + [p])
        except psutil.Error: pass
    for p in objetivos:
        try: p.terminate()
        except psutil.Error: pass
    _, vivos = psutil.wait_procs(objetivos, timeout=1.0)
    for p in vivos:
        try: p.kill()
        except psutil.Error: pass
    psutil.wait_procs(vivos, timeout=0.5)

def vigilar():
    while not _vig_fin.is_set():
        if dota_fn(): _dota_ev.set(); matar_propios()
        _vig_fin.wait(POLL_DOTA)

def mira_pc(d):
    if (tanda.B / "PARAR").exists() or (BASE / "PARAR").exists(): raise tanda.Parar()
    if _dota_ev.is_set() or dota_fn(): _dota_ev.set(); matar_propios(); raise DotaActivo()
    if (d / "SALTAR").exists(): raise tanda.Apartar("saltada a mano")

class _Sub:
    def __getattr__(self, n): return getattr(subprocess, n)
    def Popen(self, cmd, *a, **kw):
        if _dota_ev.is_set() or dota_fn(): _dota_ev.set(); raise DotaActivo()
        kw["creationflags"] = kw.get("creationflags", 0) | 0x08000000  # CREATE_NO_WINDOW
        p = _REAL_POPEN(cmd, *a, **kw)
        try:
            with _lock: ACTIVOS[p.pid] = psutil.Process(p.pid).create_time()
        except psutil.Error: pass
        if not (isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).lower().startswith("ffmpeg")):
            threading.Thread(target=regulador_pc.regular, args=([p.pid],),
                             kwargs={"terminado": lambda: p.poll() is not None}, daemon=True).start()
        return p
    def run(self, cmd, *a, input=None, capture_output=False, **kw):
        if capture_output: kw["stdout"] = kw["stderr"] = subprocess.PIPE
        if input is not None: kw["stdin"] = subprocess.PIPE
        p = self.Popen(cmd, *a, **kw); out, err = p.communicate(input)
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)

def esperar_sin_dota(espera=ESPERA_DOTA):
    while True:
        while dota_fn():
            if (tanda.B / "PARAR").exists() or (BASE / "PARAR").exists(): raise tanda.Parar()
            avance_pc("dota", "pausado: dota2.exe abierto"); time.sleep(POLL_DOTA)
        t0 = time.time()
        while time.time() - t0 < espera:
            if (tanda.B / "PARAR").exists() or (BASE / "PARAR").exists(): raise tanda.Parar()
            if dota_fn(): break
            avance_pc("dota", f"Dota cerrado, retomando en {max(0, espera - (time.time() - t0)):.0f} s")
            time.sleep(min(POLL_DOTA, max(0.2, espera - (time.time() - t0))))
        else:
            _dota_ev.clear(); return

def espacio_ok(m, d):
    ya = (d / "original.mkv").stat().st_size if (d / "original.mkv").exists() else 0
    return shutil.disk_usage(BASE).free - (max(0, m["tam"] - ya) + int(tanda.tope(m))) >= MIN_LIBRE

def limpiar_temporales(k):
    d = BASE / k
    if d.resolve().parent != BASE.resolve() or not tanda.est(k).get("subida"): return
    for x in d.iterdir():
        if x.name == "estado.json": continue
        if x.is_dir(): shutil.rmtree(x, ignore_errors=True)
        else: x.unlink(missing_ok=True)

def en_portatil_o_plan(titulo, plan):
    nt = norm(titulo)
    if any(nt in norm(r) for _, r, _ in PELIS_PORTATIL): return "en lista de la portatil"
    if not plan.exists(): return "PLAN_COMPRESION.md no encontrado (no se arriesga duplicar)"
    txt = plan.read_text(encoding="utf-8", errors="replace")
    for lin in txt.splitlines():
        if nt in norm(lin) and ("|" in lin or any(w in lin.lower() for w in ("liviana", "en el nas", "en curso", "copiada", "convertida"))):
            return "ya hecha o en curso en PLAN_COMPRESION.md"
    return None

def buscar_en_nas(titulo):
    rc, out = tanda.nas("find /volume1/video/peliculas -maxdepth 2 -type f -iname '*.mkv'")
    if rc != 0: raise RuntimeError("no pude listar peliculas en el NAS")
    rutas = [l.strip() for l in out.splitlines() if l.strip().removeprefix(tanda.V) == RUTAS[titulo]]
    if not rutas: return None
    r_full = rutas[0]; r_rel = r_full.removeprefix(tanda.V)
    car = r_rel.rsplit("/", 1)[0]; nom = car.split("/")[-1]
    base_liv = tanda.V + car + "/" + nom + " - LIVIANA"
    if tanda.nas(f"test -e {shlex.quote(base_liv + '.mkv')} -o -e {shlex.quote(base_liv + '.subiendo')}")[0] == 0:
        return "EXISTE_LIVIANA"
    tam = int(tanda.nas(f"stat -c %s {shlex.quote(r_full)}")[1])
    return {"ruta": r_rel, "tam": tam, "dur": 0.0}

def reservar(plan, k, titulo, estado, extra=None):
    carp = plan.parent / "reservas_pc"; carp.mkdir(parents=True, exist_ok=True)
    f = carp / f"{k}.json"; yo = socket.gethostname()
    if f.exists() and estado == "en curso":
        prev = json.loads(f.read_text(encoding="utf-8"))
        if prev.get("pc") != yo and prev.get("estado") == "en curso": return False
    datos = {"clave": k, "pelicula": titulo, "pc": yo, "pid": os.getpid(), "estado": estado,
             "fecha": time.strftime("%Y-%m-%d %H:%M:%S"), **(extra or {})}
    tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, f); return True

def ejecutar_paso(k, fn, *a, limpiar_liviana=False):
    while True:
        try: return fn(*a)
        except (DotaActivo, RuntimeError):
            if not (_dota_ev.is_set() or dota_fn()): raise
            if limpiar_liviana and not tanda.est(k).get("convertida"): (tanda.B / k / "liviana.mkv").unlink(missing_ok=True)
            esperar_sin_dota()

def procesar_pelicula(k, titulo, plan):
    if (BASE / k / "estado.json").exists() and (tanda.est(k).get("apartada") or tanda.est(k).get("subida")):
        avance_pc(k, "saltada: ya terminada o descartada antes"); return
    motivo = en_portatil_o_plan(titulo, plan)
    if motivo: avance_pc(k, f"saltada: {motivo}"); return
    m = buscar_en_nas(titulo)
    if not m or m == "EXISTE_LIVIANA": avance_pc(k, f"saltada: {m or 'no encontrada en NAS'}"); return
    d = BASE / k; d.mkdir(parents=True, exist_ok=True)
    if not espacio_ok(m, d): avance_pc(k, "saltada: quedarian menos de 60 GB libres en C:"); return
    if not reservar(plan, k, titulo, "en curso"): avance_pc(k, "saltada: reservada por otra PC"); return
    tanda.M = {k: m}; tanda.est(k, inicio=tanda.est(k).get("inicio") or time.strftime("%d-%m %H:%M"))
    ejecutar_paso(k, tanda.traer, k, m)
    info = tanda.pistas(d / "original.mkv"); m["dur"] = float(info["format"]["duration"])
    auds = [str(st["index"]) for st in info["streams"] if st.get("codec_type") == "audio"]
    ejecutar_paso(k, tanda.revisar, k, m)
    ejecutar_paso(k, tanda.probar, k, m, auds)
    ejecutar_paso(k, tanda.convertir, k, m, auds, limpiar_liviana=True)
    ejecutar_paso(k, tanda.subir, k, m)
    if tanda.est(k).get("subida"):
        tanda.est(k, estado="lista para que PADRE compruebe")
        reservar(plan, k, titulo, "lista para que PADRE compruebe", {"tam": tanda.est(k).get("tam"), "vmaf": tanda.est(k).get("vmaf")})
        limpiar_temporales(k); avance_pc(k, "lista para que PADRE compruebe (temporales borrados)")

def probar():
    global dota_fn
    tmp = BASE / "_prueba"; shutil.rmtree(tmp, ignore_errors=True); d = tmp / "demo"; d.mkdir(parents=True)
    tanda.B = tmp; sim = {"dota": False}; dota_fn = lambda: sim["dota"]
    _vig_fin.clear(); _dota_ev.clear()
    hv = threading.Thread(target=vigilar, daemon=True); hv.start()
    ajeno = _REAL_POPEN([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        tanda.corre(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=20", "-c:v", "mpeg4", "-q:v", "5", "sintetico.mkv"], d, "prueba", 20, "sintetico")
        t_dota = [0.0]
        def lanzar_dota(): time.sleep(1.0); t_dota[0] = time.time(); sim["dota"] = True
        threading.Thread(target=lanzar_dota, daemon=True).start()
        corte_ok, dt = False, 99.0
        try: tanda.corre(["-re", "-i", "sintetico.mkv", "-c:v", "mpeg4", "-q:v", "5", "salida.mkv"], d, "prueba", 20, "convirtiendo")
        except (DotaActivo, RuntimeError):
            if _dota_ev.is_set(): dt = time.time() - t_dota[0]; corte_ok = dt < 5.0
        ajeno_ok = ajeno.poll() is None
        (d / "salida.mkv").unlink(missing_ok=True); sim["dota"] = False; esperar_sin_dota(espera=2)
        tanda.corre(["-i", "sintetico.mkv", "-c:v", "mpeg4", "-q:v", "5", "salida.mkv"], d, "prueba", 20, "retomando")
        retoma_ok = (d / "salida.mkv").exists() and (d / "salida.mkv").stat().st_size > 0
        (tmp / "PARAR").write_text("1", encoding="utf-8"); parar_ok = False
        try: tanda.corre(["-re", "-i", "sintetico.mkv", "-f", "null", "-"], d, "prueba", 20, "parar")
        except tanda.Parar: parar_ok = True
        avance_ok = (BASE / "avance.txt").exists()
        res = [("corte < 5 s", corte_ok, f"{dt:.2f} s"), ("ajeno intacto", ajeno_ok, ""),
               ("retoma limpia", retoma_ok, ""), ("PARAR funciona", parar_ok, ""), ("avance.txt", avance_ok, "")]
        for nom, ok, det in res: print(f"{'BIEN' if ok else 'MAL'}: {nom}" + (f" ({det})" if det else ""))
        todo = all(ok for _, ok, _ in res); print("RESULTADO:", "BIEN" if todo else "MAL")
        return 0 if todo else 1
    finally:
        _vig_fin.set(); matar_propios(); ajeno.terminate(); ajeno.wait(2); shutil.rmtree(tmp, ignore_errors=True)

def main():
    BASE.mkdir(parents=True, exist_ok=True)
    tanda.B, tanda.PLAN, tanda.FPS, tanda.avance, tanda.mira, tanda.s = BASE, _buscar_plan(), {}, avance_pc, mira_pc, _Sub()
    if "--probar" in sys.argv[1:]: return probar()
    unico = socket.socket()
    try: unico.bind(("127.0.0.1", 47319))
    except OSError: sys.exit("tanda_pc ya esta corriendo")
    hv = threading.Thread(target=vigilar, daemon=True); hv.start()
    try:
        esperar_sin_dota(espera=0)
        for k, titulo in MIS_PELIS:
            try: procesar_pelicula(k, titulo, tanda.PLAN)
            except tanda.Apartar as e: tanda.est(k, apartada=str(e)); avance_pc(k, f"apartada: {e}")
        avance_pc("fin", "tanda PC terminada")
    except tanda.Parar: avance_pc("parar", "detenido limpio por PARAR")
    finally: _vig_fin.set(); matar_propios()
    return 0

if __name__ == "__main__": sys.exit(main())
