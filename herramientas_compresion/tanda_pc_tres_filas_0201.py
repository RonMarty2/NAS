"""tanda_pc.py - Tanda de peliculas en PC (RTX) con tres filas en paralelo, pausada si juega Dota."""
import hashlib, json, os, queue, re, shlex, shutil, socket, subprocess, sys, threading, time, unicodedata
from pathlib import Path
import psutil

BASE = Path(r"C:\Users\lmigu\AppData\Local\peliculas_pc")
MIS_PELIS = [("arana2", "El hombre araña 2 (2004)"), ("coco", "Coco (2017)"), ("arana3", "El hombre araña 3 (2007)"),
             ("polter", "Poltergeist Activity (2015)"), ("fairy", "Fairy Tail Dragon Cry (2017)"),
             ("toy5", "Toy Story 5 (2026)"), ("scream2", "Scream 2 Grita y vuelve a Gritar (1997)"),
             ("hope", "Hope El primer impacto (2026)"), ("alien3", "Alien³ (1992)")]
CEDIDAS = {"Poltergeist Activity (2015)", "Fairy Tail Dragon Cry (2017)",
           "Toy Story 5 (2026)", "Scream 2 Grita y vuelve a Gritar (1997)", "Hope El primer impacto (2026)", "Alien³ (1992)"}
RUTAS = {"El hombre araña 2 (2004)": "peliculas/El hombre araña 2 (2004)/El hombre araña 2 (2004).mkv",
         "Coco (2017)": "peliculas/Coco (2017)/Coco (2017).mkv",
         "El hombre araña 3 (2007)": "peliculas/El hombre araña 3 (2007)/El hombre araña 3 (2007).mkv",
         "Poltergeist Activity (2015)": "peliculas/Poltergeist Activity (2015)/Poltergeist Activity (2015).mkv",
         "Fairy Tail Dragon Cry (2017)": "peliculas/Fairy Tail Dragon Cry (2017)/Fairy Tail Dragon Cry (2017).mkv",
         "Toy Story 5 (2026)": "peliculas infantiles/Toy Story 5 (2026)/Toy Story 5 (2026).mkv",
         "Scream 2 Grita y vuelve a Gritar (1997)": "peliculas/Scream 2 Grita y vuelve a Gritar (1997)/Scream 2 Grita y vuelve a Gritar (1997).mkv",
         "Hope El primer impacto (2026)": "peliculas/Hope El primer impacto (2026)/Hope El primer impacto (2026).mkv",
         "Alien³ (1992)": "peliculas/Alien³ (1992)/Alien³ (1992).mkv"}
SMB = Path(r"\\RONNAS\video")
POLL_DOTA, ESPERA_DOTA, MIN_LIBRE = 3.0, 120, 60 * 10**9
_REAL_POPEN = subprocess.Popen
_HERE = Path(__file__).resolve().parent
for _p in (_HERE, Path(r"C:\Users\lmigu\SynologyDrive\12.NUBES\_AGENTES_CENTRAL\herramientas"),
           Path(r"C:\Users\lmigu\SynologyDrive\_AGENTES_CENTRAL\herramientas")):
    if _p.exists() and str(_p) not in sys.path: sys.path.insert(0, str(_p))
import regulador_pc

class DotaActivo(Exception): pass
_lock, _m_lock, _dota_lock, _av_lock, _espera_lock = (threading.Lock() for _ in range(5))
_dota_ev, _parar_ev, _vig_fin = threading.Event(), threading.Event(), threading.Event()
_cortes_dota, _filas_txt, _fila = 0, {}, threading.local()
ACTIVOS, dota_fn = {}, regulador_pc.dota_abierto

class _MDict(dict):
    def __iter__(self):
        with _m_lock: return iter(list(super().keys()))
    def __missing__(self, k): return {"tam": 4e9}

def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()).strip()

def cargar_tanda():
    shim = BASE / ".shim" / "Temp" / "pelis8"; shim.mkdir(parents=True, exist_ok=True)
    stubs = [{"ruta": r + "x.mkv", "tam": 1, "dur": 1} for r in (
        "peliculas/Ne Zha (2019)/", "peliculas/Deadpool (2016)/", "peliculas/¡Marcianos al ataque! (1996)/",
        "peliculas/Quiero Matar a mi Jefe 2 (2014)/", "peliculas/Duna (2021)/", "peliculas/El regreso del Jedi (1983)/")]
    tmp = shim / f"lista.{os.getpid()}.tmp"; tmp.write_text(json.dumps(stubs), encoding="utf-8")
    try: os.replace(tmp, shim / "lista.json")
    except OSError: tmp.unlink(missing_ok=True)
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
tanda.tope = lambda m: min(m["tam"] * .6, m["tam"] - 4e9, 12e9)

def _buscar_plan():
    for c in (os.environ.get("PLAN_COMPRESION", ""), str(_HERE.parent / "PLAN_COMPRESION.md"), str(tanda.PLAN),
              r"C:\Users\lmigu\SynologyDrive\NAS\PLAN_COMPRESION.md", r"C:\Users\lmigu\SynologyDrive\12.NUBES\NAS\PLAN_COMPRESION.md"):
        if c and Path(c).exists(): return Path(c)
    return tanda.PLAN

def _escribir_avance():
    cuerpo = "\n".join(_filas_txt[s] for s in ("estado", "copia", "tarjeta", "subida") if s in _filas_txt) + "\n"
    tmp = tanda.B / "avance.tmp"; tmp.write_text(cuerpo, encoding="utf-8"); os.replace(tmp, tanda.B / "avance.txt")

def avance_pc(quien, t=""):
    slot = "estado" if quien in ("fin", "parar", "dota") else getattr(_fila, "nombre", "copia")
    linea = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{quien}] {t}"
    with _av_lock:
        tanda.B.mkdir(parents=True, exist_ok=True); _filas_txt[slot] = linea; _escribir_avance()

def _limpiar_estado_dota():
    with _av_lock:
        if "[dota]" in _filas_txt.get("estado", ""):
            _filas_txt.pop("estado", None); tanda.B.mkdir(parents=True, exist_ok=True); _escribir_avance()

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

def _activar_dota():
    global _cortes_dota
    with _dota_lock:
        if not _dota_ev.is_set(): _cortes_dota += 1; _dota_ev.set()
    matar_propios()

def hay_parar():
    if _parar_ev.is_set() or (tanda.B / "PARAR").exists() or (BASE / "PARAR").exists():
        _parar_ev.set(); matar_propios(); return True
    return False

def vigilar():
    while not _vig_fin.is_set():
        if hay_parar(): break
        if dota_fn(): _activar_dota()
        _vig_fin.wait(1.0)

def mira_pc(d):
    if hay_parar(): raise tanda.Parar()
    if _dota_ev.is_set() or dota_fn(): _activar_dota(); raise DotaActivo()
    if (d / "SALTAR").exists(): raise tanda.Apartar("saltada a mano")

class _Sub:
    def __getattr__(self, n): return getattr(subprocess, n)
    def Popen(self, cmd, *a, **kw):
        if hay_parar(): raise tanda.Parar()
        if _dota_ev.is_set() or dota_fn(): _activar_dota(); raise DotaActivo()
        kw["creationflags"] = kw.get("creationflags", 0) | 0x08000000
        p = _REAL_POPEN(cmd, *a, **kw)
        try:
            with _lock: ACTIVOS[p.pid] = psutil.Process(p.pid).create_time()
        except psutil.Error: pass
        if not (isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).lower().startswith("ffmpeg")):
            threading.Thread(target=regulador_pc.regular, args=([p.pid],), kwargs={"terminado": lambda: p.poll() is not None}, daemon=True).start()
        return p
    def run(self, cmd, *a, input=None, capture_output=False, **kw):
        if capture_output: kw["stdout"] = kw["stderr"] = subprocess.PIPE
        if input is not None: kw["stdin"] = subprocess.PIPE
        p = self.Popen(cmd, *a, **kw); out, err = p.communicate(input)
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)

def esperar_sin_dota(espera=ESPERA_DOTA):
    if hay_parar(): raise tanda.Parar()
    if not (_dota_ev.is_set() or dota_fn() or _espera_lock.locked()): return
    with _espera_lock:
        if hay_parar(): raise tanda.Parar()
        if not (_dota_ev.is_set() or dota_fn()): return
        while True:
            while dota_fn():
                if hay_parar(): raise tanda.Parar()
                avance_pc("dota", "pausado: dota2.exe abierto"); _parar_ev.wait(POLL_DOTA)
            t0 = time.time()
            while time.time() - t0 < espera:
                if hay_parar(): raise tanda.Parar()
                if dota_fn(): break
                rest = max(0, espera - (time.time() - t0))
                avance_pc("dota", f"Dota cerrado, retomando en {rest:.0f} s")
                _parar_ev.wait(min(POLL_DOTA, max(0.2, rest)))
            else:
                _dota_ev.clear(); _limpiar_estado_dota(); return

def espacio_ok(k, m):
    with _m_lock: activas = dict(tanda.M)
    activas[k] = m; pend = 0
    for x, mx in activas.items():
        ex = tanda.est(x)
        if ex.get("apartada") or ex.get("subida"): continue
        dx = tanda.B / x
        if not ex.get("huella"):
            ya = (dx / "original.mkv").stat().st_size if (dx / "original.mkv").exists() else 0
            pend += max(0, mx["tam"] - ya)
        if not ex.get("convertida"):
            yal = (dx / "liviana.mkv").stat().st_size if (dx / "liviana.mkv").exists() else 0
            pend += max(0, int(tanda.tope(mx)) - yal)
    return shutil.disk_usage(tanda.B).free - pend >= MIN_LIBRE

def limpiar_temporales(k):
    d = tanda.B / k
    if d.resolve().parent != tanda.B.resolve() or not tanda.est(k).get("subida"): return
    for x in d.iterdir():
        if x.name == "estado.json": continue
        if x.is_dir(): shutil.rmtree(x, ignore_errors=True)
        else: x.unlink(missing_ok=True)

def en_portatil_o_plan(titulo, plan):
    nt = norm(titulo)
    if any(nt in norm(r) for _, r, _ in PELIS_PORTATIL): return "en lista de la portatil"
    if titulo in CEDIDAS: return None
    if not plan.exists(): return "PLAN_COMPRESION.md no encontrado (no se arriesga duplicar)"
    for lin in plan.read_text(encoding="utf-8", errors="replace").splitlines():
        if nt in norm(lin) and ("|" in lin or any(w in lin.lower() for w in ("liviana", "en el nas", "en curso", "copiada", "convertida"))):
            return "ya hecha o en curso en PLAN_COMPRESION.md"
    return None

def buscar_en_nas(titulo, k=None):
    r_rel = RUTAS[titulo]; r_full = tanda.V + r_rel
    rc, _ = tanda.nas(f"test -f {shlex.quote(r_full)}")
    if rc not in (0, 1): raise RuntimeError(f"fallo ssh al comprobar {r_rel} (rc={rc})")
    if rc == 1: return None
    car = r_rel.rsplit("/", 1)[0]; nom = car.split("/")[-1]; base_liv = tanda.V + car + "/" + nom + " - LIVIANA"
    rc_m, _ = tanda.nas(f"test -e {shlex.quote(base_liv + '.mkv')}")
    if rc_m not in (0, 1): raise RuntimeError(f"fallo ssh al comprobar liviana (rc={rc_m})")
    if rc_m == 0: return "EXISTE_LIVIANA"
    rc_s, _ = tanda.nas(f"test -e {shlex.quote(base_liv + '.subiendo')}")
    if rc_s not in (0, 1): raise RuntimeError(f"fallo ssh al comprobar .subiendo (rc={rc_s})")
    if rc_s == 0:
        e = tanda.est(k) if k else {}
        if not (e.get("controlada") and not e.get("subida")): return "EXISTE_LIVIANA"
    rc_st, out_st = tanda.nas(f"stat -c %s {shlex.quote(r_full)}")
    if rc_st != 0: raise RuntimeError(f"fallo stat en NAS (rc={rc_st})")
    return {"ruta": r_rel, "tam": int(out_st), "dur": 0.0}

def _info_nas(m):
    r_full = tanda.V + m["ruta"]
    rc, out = tanda.nas(f"/var/packages/CodecPack/target/bin/ffprobe -v error -print_format json -show_format -show_streams {shlex.quote(r_full)}")
    if rc != 0 or not out.strip().startswith("{"):
        out = tanda.sonda(Path(r"\\RONNAS\video") / m["ruta"], "-print_format", "json", "-show_format", "-show_streams")
    info = json.loads(out); m["dur"] = float(info["format"]["duration"])
    vst = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    fps = 24000 / 1001
    if vst and vst.get("avg_frame_rate"):
        n, _, den = vst["avg_frame_rate"].partition("/")
        if float(den or 1) > 0 and float(n) > 0: fps = float(n) / float(den or 1)
    m["fps"] = fps
    return [str(s["index"]) for s in info["streams"] if s.get("codec_type") == "audio"]

def peso_antes(k, m, auds):
    d = tanda.B / k; e = tanda.est(k); o = d / "original.mkv"; dur = m["dur"]; t = d / "t"; r = tanda.V + m["ruta"]
    if e.get("previa") or e.get("huella") or e.get("cq") or (o.exists() and o.stat().st_size == m["tam"]): return
    shutil.rmtree(t, ignore_errors=True); t.mkdir(exist_ok=True)
    try:
        pb = 0; cub = 0.0; x = {}; idx = None
        for i in range(6):
            T = dur * (i + .5) / 6; f = t / f"trozo_{i}.mkv"; mira_pc(d); avance_pc("copia", f"{k}: peso con trozos, trayendo {i+1} de 6")
            with open(f, "wb") as g:
                p = tanda.s.Popen(tanda.SSH + [f"nice -n 19 /var/packages/CodecPack/target/bin/ffmpeg41 -v error -nostdin -copyts -ss {T:.3f} -i {shlex.quote(r)} -map 0 -map -0:d -map -0:t -c copy -to {T + 26:.3f} -f matroska -"], stdin=subprocess.DEVNULL, stdout=g, stderr=subprocess.DEVNULL)
                try:
                    while True:
                        try: p.wait(2); break
                        except subprocess.TimeoutExpired: mira_pc(d)
                except BaseException: p.kill(); p.wait(); raise
            if p.returncode or not f.exists() or f.stat().st_size == 0: raise RuntimeError(f"trozo {i} vacio o cortado (codigo {p.returncode})")
            st = float(tanda.sonda(f, "-show_entries", "format=start_time", "-of", "csv=p=0").strip().strip(","))
            if st > T: st = T
            ss = T - st; c = f"t/c_{i}.mkv"; avance_pc("copia", f"{k}: peso con trozos, codificando {i+1} de 6")
            tanda.corre(["-ss", f"{ss:.3f}", "-t", "20", "-i", f"t/trozo_{i}.mkv", "-map", "0:v:0", "-an", "-sn", "-map_chapters", "-1", "-fps_mode", "passthrough", *tanda.video(24), c], d, que="peso con trozos")
            pb += (d / c).stat().st_size
            if idx is None:
                P = tanda.pistas(f)["streams"]; idx = [int(a.strip("n")) for a in auds]
                for j in idx:
                    if not any(q["index"] == j and q["codec_type"] == "audio" for q in P): raise RuntimeError(f"la pista {j} del trozo no es audio: cambio el orden")
                idx += [q["index"] for q in P if q["codec_type"] == "subtitle"]
            fin = min(T + 26, dur); cub += max(fin - st, .1)
            for l in tanda.sonda(f, "-show_entries", "packet=stream_index,size,pts_time", "-of", "csv=p=0").splitlines():
                q = l.split(",")
                try: n, pt, sz = int(q[0]), float(q[1]), int(q[2])
                except (ValueError, IndexError): continue
                if n in idx and st - .01 <= pt < fin + .01: x[n] = x.get(n, 0) + sz
            mira_pc(d)
        for a in auds:
            j = int(a.strip("n"))
            if a.endswith("n"): x[j] = min(x.get(j, 0) / cub * dur, dur * 1536000 / 8)
            else: x[j] = x.get(j, 0) / cub * dur
        otros = sum(v / cub * dur if n not in [int(a.strip("n")) for a in auds] else v for n, v in x.items())
        g = (pb / 120 * dur + otros) / 1e9; fps = round(m.get("fps", 24000 / 1001), 1)
        y = f"{g:.1f} GB ({g*1e9/m['tam']*100:.0f} % de la original), {fps} cuadros por segundo"; tanda.di(f"{k}: peso con trozos: {y}")
        if g * 1e9 > tanda.tope(m): raise tanda.Apartar(f"no conviene (pide 60 % o menos y ahorrar 4 GB): quedaria en {y} | medido con trozos, sin copiarla")
        tanda.est(k, previa=y)
    finally: shutil.rmtree(t, ignore_errors=True)

def sin_lectura_ssh(m):
    rc, _ = tanda.nas(f"test -r {shlex.quote(tanda.V + m['ruta'])}")
    if rc not in (0, 1): raise RuntimeError(f"fallo ssh al comprobar lectura (rc={rc})")
    return rc == 1

def traer_red(k, m):
    # Original protegida: la cuenta SSH no la lee. Se copia por la carpeta de red, sin cambiarle ningun permiso.
    d = tanda.B / k; o = d / "original.mkv"; src = SMB / m["ruta"]
    if tanda.est(k).get("huella"): return
    h = hashlib.sha256(); n = 0; u = 0.0
    with open(src, "rb") as f, open(o, "wb") as g:
        while b := f.read(4 << 20):
            mira_pc(d); g.write(b); h.update(b); n += len(b)
            if time.time() - u > 10: u = time.time(); avance_pc("copia", f"{k}: por la red {n/1e9:.1f} de {m['tam']/1e9:.1f} GB")
    if n != m["tam"]: raise RuntimeError(f"copia incompleta: {n} de {m['tam']}")
    avance_pc("copia", f"{k}: comparando huella")
    hl, vac = tanda.huella(o, d)
    if hl != h.hexdigest(): o.unlink(); raise RuntimeError("huella distinta: se copia de nuevo")
    tanda.est(k, huella=hl, vacios_64k=vac); tanda.di(f"{k}: copiada por la red, huella igual, tramos vacios de 64 KB: {vac}")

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

def ejecutar_paso(k, fn, *a, limpiar_liviana=False, espera_dota=ESPERA_DOTA):
    while True:
        corte0 = _cortes_dota
        if limpiar_liviana and not tanda.est(k).get("convertida"):
            (tanda.B / k / "liviana.mkv").unlink(missing_ok=True)
        try: return fn(*a)
        except (DotaActivo, RuntimeError, OSError):
            if hay_parar(): raise tanda.Parar()
            if corte0 == _cortes_dota and not (_dota_ev.is_set() or dota_fn()): raise
            if dota_fn(): _activar_dota()
            esperar_sin_dota(espera_dota)

def intentar(k, que, fn, *a, limpiar_liviana=False, espera_dota=ESPERA_DOTA, espera_falla=5):
    for n in range(3):
        try:
            res = ejecutar_paso(k, fn, *a, limpiar_liviana=limpiar_liviana, espera_dota=espera_dota)
            tanda.est(k, falla=""); return True, res
        except (tanda.Parar, tanda.Apartar): raise
        except Exception as e:
            tanda.est(k, falla=f"{type(e).__name__}: {e}"[:300])
            tanda.di(f"{k}: FALLA {n+1}/3 en {que}: {type(e).__name__}: {e}")
            avance_pc(k, f"falla {n+1}/3 en {que}: {e}")
            if n < 2: _parar_ev.wait(espera_falla)
    return False, None

def _paso_copia(k, titulo, plan, ed, ef):
    d = tanda.B / k; d.mkdir(parents=True, exist_ok=True); e = tanda.est(k)
    if e.get("apartada") or e.get("subida"): avance_pc(k, "saltada: ya terminada o descartada antes"); return None
    motivo = en_portatil_o_plan(titulo, plan)
    if motivo: avance_pc(k, f"saltada: {motivo}"); return None
    ok, m = intentar(k, "buscar_nas", buscar_en_nas, titulo, k, espera_dota=ed, espera_falla=ef)
    if not ok: return None
    if not m or m == "EXISTE_LIVIANA": avance_pc(k, f"saltada: {m or 'no encontrada en NAS'}"); return None
    if not reservar(plan, k, titulo, "en curso"): avance_pc(k, "saltada: reservada por otra PC"); return None
    ok_l, red = intentar(k, "permiso", sin_lectura_ssh, m, espera_dota=ed, espera_falla=ef)
    if not ok_l: return None
    ok_i, auds = (False, None) if red else intentar(k, "info_nas", _info_nas, m, espera_dota=ed, espera_falla=ef)
    if ok_i: intentar(k, "peso_antes", peso_antes, k, m, auds, espera_dota=ed, espera_falla=ef)
    while not espacio_ok(k, m):
        if hay_parar(): raise tanda.Parar()
        with _m_lock: otras = len(tanda.M)
        if not otras: avance_pc(k, "saltada: quedarian menos de 60 GB libres en C:"); return None
        avance_pc(k, "esperando espacio (60 GB libres)"); _parar_ev.wait(5)
    with _m_lock: tanda.M[k] = m
    tanda.est(k, inicio=tanda.est(k).get("inicio") or time.strftime("%d-%m %H:%M"))
    ok, _ = intentar(k, "traer", traer_red if red else tanda.traer, k, m, espera_dota=ed, espera_falla=ef)
    return m if ok else None

def _paso_tarjeta(k, titulo, m, ed, ef):
    d = tanda.B / k; e = tanda.est(k)
    if e.get("controlada"): return True
    ok, info = intentar(k, "pistas", tanda.pistas, d / "original.mkv", espera_dota=ed, espera_falla=ef)
    if not ok: return False
    m["dur"] = float(info["format"]["duration"])
    vst = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    if vst and vst.get("avg_frame_rate"):
        n, _, den = vst["avg_frame_rate"].partition("/")
        if float(den or 1) > 0 and float(n) > 0: tanda.FPS[k] = float(n) / float(den or 1)
    auds = [str(s["index"]) for s in info["streams"] if s.get("codec_type") == "audio"]
    if not intentar(k, "revisar", tanda.revisar, k, m, espera_dota=ed, espera_falla=ef)[0]: return False
    if not e.get("cq") and not intentar(k, "probar", tanda.probar, k, m, auds, espera_dota=ed, espera_falla=ef)[0]: return False
    return intentar(k, "convertir", tanda.convertir, k, m, auds, limpiar_liviana=True, espera_dota=ed, espera_falla=ef)[0]

def _paso_subida(k, titulo, m, plan, ed, ef):
    if not intentar(k, "subir", tanda.subir, k, m, espera_dota=ed, espera_falla=ef)[0]: return
    if tanda.est(k).get("subida"):
        tanda.est(k, estado="lista para que PADRE compruebe")
        reservar(plan, k, titulo, "lista para que PADRE compruebe", {"tam": tanda.est(k).get("tam"), "vmaf": tanda.est(k).get("vmaf")})
        limpiar_temporales(k); avance_pc(k, "lista para que PADRE compruebe (temporales borrados)")

def correr_tanda(pelis, plan, fn_copia=None, fn_tarjeta=None, fn_subida=None, espera_dota=ESPERA_DOTA, espera_falla=5):
    tanda.M = _MDict(); _filas_txt.clear(); _parar_ev.clear()
    q_tar, q_sub, sem, muerta = queue.Queue(), queue.Queue(), threading.Semaphore(2), threading.Event()
    fn_copia, fn_tarjeta, fn_subida = fn_copia or _paso_copia, fn_tarjeta or _paso_tarjeta, fn_subida or _paso_subida
    def _apartar(k, e):
        tanda.est(k, apartada=str(e)); tanda.di(f"{k}: APARTADA: {e}"); avance_pc(k, f"apartada: {e}")
    def h_copia():
        _fila.nombre = "copia"
        try:
            for k, tit in pelis:
                if hay_parar() or muerta.is_set(): break
                while not sem.acquire(timeout=0.3):
                    if hay_parar() or muerta.is_set(): return
                puesto = False
                try:
                    m = fn_copia(k, tit, plan, espera_dota, espera_falla)
                    if m is not None: q_tar.put((k, tit, m)); puesto = True
                    else:
                        with _m_lock: tanda.M.pop(k, None)
                except tanda.Apartar as e:
                    _apartar(k, e)
                    with _m_lock: tanda.M.pop(k, None)
                finally:
                    if not puesto: sem.release()
        except tanda.Parar: _parar_ev.set()
        finally: q_tar.put(None)
    def h_tarjeta():
        _fila.nombre = "tarjeta"
        try:
            while not hay_parar():
                try: item = q_tar.get(timeout=0.3)
                except queue.Empty: continue
                if item is None: break
                sem.release(); k, tit, m = item
                try:
                    if fn_tarjeta(k, tit, m, espera_dota, espera_falla): q_sub.put((k, tit, m))
                    else:
                        with _m_lock: tanda.M.pop(k, None)
                except tanda.Apartar as e:
                    _apartar(k, e)
                    with _m_lock: tanda.M.pop(k, None)
        except tanda.Parar: _parar_ev.set()
        except Exception: muerta.set(); sem.release(); raise
        finally: q_sub.put(None)
    def h_subida():
        _fila.nombre = "subida"
        try:
            while not hay_parar():
                try: item = q_sub.get(timeout=0.3)
                except queue.Empty: continue
                if item is None: break
                k, tit, m = item
                try: fn_subida(k, tit, m, plan, espera_dota, espera_falla)
                except tanda.Apartar as e: _apartar(k, e)
                finally:
                    with _m_lock: tanda.M.pop(k, None)
        except tanda.Parar: _parar_ev.set()
    hs = [threading.Thread(target=f, daemon=True) for f in (h_copia, h_tarjeta, h_subida)]
    for h in hs: h.start()
    for h in hs: h.join()
    avance_pc("parar" if _parar_ev.is_set() else "fin", "detenido limpio por PARAR" if _parar_ev.is_set() else "tanda PC terminada")

def probar():
    global dota_fn
    tmp = BASE / "_prueba"; shutil.rmtree(tmp, ignore_errors=True); d = tmp / "demo"; d.mkdir(parents=True)
    tanda.B = tmp; sim = {"dota": False}; dota_fn = lambda: sim["dota"]
    _vig_fin.clear(); _dota_ev.clear(); _parar_ev.clear()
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
        (d / "salida.mkv").unlink(missing_ok=True); sim["dota"] = False; esperar_sin_dota(espera=1)
        tanda.corre(["-i", "sintetico.mkv", "-c:v", "mpeg4", "-q:v", "5", "salida.mkv"], d, "prueba", 20, "retomando")
        retoma_ok = (d / "salida.mkv").exists() and (d / "salida.mkv").stat().st_size > 0
        st_l = threading.Lock(); st = {"adel": 0, "max_adel": 0, "tar": 0, "max_tar": 0, "solap": False, "sub": set()}
        def mk_c(k, tit, pl, ed, ef):
            (tmp / k).mkdir(exist_ok=True); m = {"tam": 1000, "dur": 1.0}
            with st_l:
                st["adel"] += 1; st["max_adel"] = max(st["max_adel"], st["adel"])
                if st["tar"] > 0: st["solap"] = True
            _parar_ev.wait(0.15); (tmp / k / "original.mkv").write_bytes(b"orig-" + k.encode())
            tanda.est(k, huella="ok"); return m
        def mk_t(k, tit, m, ed, ef):
            def _t():
                with st_l: st["adel"] -= 1; st["tar"] += 1; st["max_tar"] = max(st["max_tar"], st["tar"])
                try:
                    _parar_ev.wait(0.45)
                    if k == "p2": raise RuntimeError("fallo simulado")
                    dat = b"liv-" + k.encode(); (tmp / k / "liviana.mkv").write_bytes(dat)
                    tanda.est(k, convertida="1", controlada=hashlib.sha256(dat).hexdigest())
                finally:
                    with st_l: st["tar"] -= 1
            return intentar(k, "tar", _t, espera_dota=ed, espera_falla=ef)[0]
        def mk_s(k, tit, m, pl, ed, ef):
            _parar_ev.wait(0.15); (tmp / k / "sub.mkv").write_bytes((tmp / k / "liviana.mkv").read_bytes())
            tanda.est(k, subida="1"); st["sub"].add(k)
        correr_tanda([("p1", "P1"), ("p2", "P2"), ("p3", "P3"), ("p4", "P4")], tmp / "P.md", mk_c, mk_t, mk_s, 1, 0.05)
        filas_ok = st["solap"] and st["max_tar"] == 1 and st["max_adel"] <= 2 and st["sub"] == {"p1", "p3", "p4"} and bool(tanda.est("p2").get("falla"))
        dts, intentos = {"c": 99.0, "s": 99.0}, {"c": 0, "s": 0}
        def _sub_largo(tag, dst):
            intentos[tag] += 1; dur_s = "20" if intentos[tag] == 1 else "0.2"
            p = tanda.s.Popen([sys.executable, "-c", f"import time; time.sleep({dur_s})"])
            if tag + "0" not in dts:
                def _cut(): time.sleep(0.5); dts[tag + "0"] = time.time(); sim["dota"] = True
                threading.Thread(target=_cut, daemon=True).start()
            try:
                while p.poll() is None: mira_pc(tmp / "d1"); time.sleep(0.1)
            except DotaActivo:
                dts[tag] = min(dts[tag], time.time() - dts[tag + "0"]); raise
            dst.write_bytes(b"dato-unico-d1")
        def dc(k, tit, pl, ed, ef):
            (tmp / k).mkdir(exist_ok=True)
            intentar(k, "c", lambda: _sub_largo("c", tmp / k / "original.mkv"), espera_dota=ed, espera_falla=ef)
            return {"tam": 100, "dur": 1.0}
        def dt_fn(k, tit, m, ed, ef):
            dat = (tmp / k / "original.mkv").read_bytes(); (tmp / k / "liviana.mkv").write_bytes(dat)
            tanda.est(k, controlada=hashlib.sha256(dat).hexdigest()); return True
        def ds(k, tit, m, pl, ed, ef):
            intentar(k, "s", lambda: _sub_largo("s", tmp / k / "sub.mkv"), espera_dota=ed, espera_falla=ef); tanda.est(k, subida="1")
        def _desactiva():
            while not _vig_fin.is_set():
                if sim["dota"]: time.sleep(1.2); sim["dota"] = False
                time.sleep(0.2)
        threading.Thread(target=_desactiva, daemon=True).start()
        correr_tanda([("d1", "D1")], tmp / "P.md", dc, dt_fn, ds, 1, 0.05)
        h_ok = hashlib.sha256((tmp / "d1" / "liviana.mkv").read_bytes()).hexdigest() == hashlib.sha256((tmp / "d1" / "sub.mkv").read_bytes()).hexdigest()
        dota_cs_ok = dts["c"] < 5.0 and dts["s"] < 5.0 and intentos["c"] >= 2 and intentos["s"] >= 2 and h_ok
        # Pruebas sustituibles sin red: peso_antes descarta sin copiar, Dota en pistas no mata tarjeta, .subiendo propia no se salta
        copiada_pa = [False]
        def pa_c(k, tit, pl, ed, ef):
            (tmp / k).mkdir(exist_ok=True)
            def _pa(): raise tanda.Apartar("descartada por peso_antes")
            intentar(k, "peso_antes", _pa, espera_dota=ed, espera_falla=ef); copiada_pa[0] = True; return {"tam": 10}
        correr_tanda([("pa1", "PA1")], tmp / "P.md", pa_c, mk_t, mk_s, 1, 0.05)
        pa_ok = (not copiada_pa[0]) and bool(tanda.est("pa1").get("apartada"))
        old_pistas, old_rev, old_pr, old_conv = tanda.pistas, tanda.revisar, tanda.probar, tanda.convertir
        old_nas = tanda.nas
        try:
            pistas_n = [0]
            def _pistas_dota(f):
                pistas_n[0] += 1
                if pistas_n[0] == 1: _activar_dota(); raise DotaActivo()
                return {"format": {"duration": "10.0"}, "streams": [{"index": 0, "codec_type": "video", "avg_frame_rate": "24/1"}, {"index": 1, "codec_type": "audio"}]}
            tanda.pistas = _pistas_dota; tanda.revisar = lambda k, m: True
            tanda.probar = lambda k, m, a: tanda.est(k, cq=24); tanda.convertir = lambda k, m, a: True
            (tmp / "pt1").mkdir(exist_ok=True)
            tar_dota_ok = _paso_tarjeta("pt1", "PT1", {"tam": 100}, 0.2, 0.05) and pistas_n[0] == 2
            (tmp / "sub1").mkdir(exist_ok=True); tanda.est("sub1", controlada="abc")
            tanda.nas = lambda cmd: (0, "12345") if cmd.startswith("stat") else (0, "") if "test -f" in cmd else (1, "") if ".mkv" in cmd else (0, "") if ".subiendo" in cmd else (0, "12345")
            RUTAS["SUB1"] = "peliculas/SUB1/SUB1.mkv"
            sub_propia_ok = isinstance(buscar_en_nas("SUB1", "sub1"), dict)
            RUTAS.pop("SUB1", None)
        finally:
            tanda.pistas, tanda.revisar, tanda.probar, tanda.convertir, tanda.nas = old_pistas, old_rev, old_pr, old_conv, old_nas
        def p_wait(k, *a):
            (tmp / k).mkdir(exist_ok=True)
            for _ in range(50): mira_pc(tmp / k); time.sleep(0.1)
            return {"tam": 10, "dur": 1.0}
        t_p = [0.0]
        def _pon_parar(): time.sleep(0.6); t_p[0] = time.time(); (tmp / "PARAR").write_text("1", encoding="utf-8")
        threading.Thread(target=_pon_parar, daemon=True).start()
        correr_tanda([("s1", "S1"), ("s2", "S2"), ("s3", "S3")], tmp / "P.md", p_wait, p_wait, p_wait, 1, 0.05)
        dt_parar = time.time() - t_p[0]
        parar_ok = dt_parar < 5.0 and "[parar]" in (tmp / "avance.txt").read_text(encoding="utf-8")
        av_real = (BASE / "avance.txt").read_text(encoding="utf-8", errors="replace") if (BASE / "avance.txt").exists() else ""
        av_ok = (tmp / "avance.txt").exists() and not any(f"[{x}]" in av_real for x in ("p1", "d1", "s1"))
        res = [("corte < 5 s", corte_ok, f"{dt:.2f} s"), ("ajeno intacto", ajeno_ok, ""), ("retoma limpia", retoma_ok, ""),
               ("3 filas solapadas / <=2 adel / 1 en tarjeta / falla aislada", filas_ok, f"adel={st['max_adel']} tar={st['max_tar']}"),
               ("Dota copia y subida < 5 s + misma huella", dota_cs_ok, f"c={dts['c']:.2f}s s={dts['s']:.2f}s"),
               ("peso_antes descarta sin copiar", pa_ok, ""), ("Dota en pistas no mata tarjeta", tar_dota_ok, ""),
               (".subiendo propia no se salta", sub_propia_ok, ""), ("PARAR 3 filas < 5 s", parar_ok, f"{dt_parar:.2f} s"),
               ("avance.txt en _prueba", av_ok, "")]
        for nom, ok, det in res: print(f"{'BIEN' if ok else 'MAL'}: {nom}" + (f" ({det})" if det else ""))
        todo = all(ok for _, ok, _ in res); print("RESULTADO:", "BIEN" if todo else "MAL"); return 0 if todo else 1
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
        esperar_sin_dota(espera=0); correr_tanda(MIS_PELIS, tanda.PLAN)
    except tanda.Parar: avance_pc("parar", "detenido limpio por PARAR")
    finally: _vig_fin.set(); matar_propios()
    return 0

if __name__ == "__main__": sys.exit(main())