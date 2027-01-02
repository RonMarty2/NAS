# Tanda de peliculas: copia por cable, comprueba, busca danos, prueba recetas, convierte, controla y sube «<nombre> - LIVIANA.mkv».
# NUNCA borra ni cambia la original. Se retoma: volver a correrlo sigue donde quedo. Parar: crear PARAR en la carpeta de trabajo;
# saltar una pelicula: crear SALTAR dentro de su carpeta. Uso: Python314 tanda.py (carpeta de trabajo: Temp/pelis8)
import ctypes, hashlib, json, os, queue, re, shlex, shutil, socket, subprocess as s, sys, threading, time
from pathlib import Path
B = Path(os.environ["LOCALAPPDATA"]) / "Temp/pelis8"; V = "/volume1/video/"
PLAN = Path("C:/SynologyDrive/SynologyDrive/NAS/PLAN_COMPRESION.md")
sys.path.insert(0, "C:/Users/lmigu/SynologyDrive/_AGENTES_CENTRAL/herramientas"); import regulador_pc
SSH = ["ssh", "-i", str(Path.home() / ".ssh/id_ed25519_nas"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10", "-o", "StrictHostKeyChecking=yes", "-o", "HostKeyAlias=100.112.204.87", "RND261190@192.168.100.216"]
# clave, comienzo de la ruta, audios que quedan (indice en la original; "n" = solo el nucleo DTS, sin la parte HD)
PELIS = [("nezha", "peliculas/Ne Zha (2019)/", ["2", "3"]), ("deadpool", "peliculas/Deadpool (2016)/", ["2", "3"]),
         ("marcianos", "peliculas/¡Marcianos al ataque! (1996)/", ["1n", "2"]), ("jefe2", "peliculas/Quiero Matar a mi Jefe 2 (2014)/", ["1", "4n"]),
         ("duna", "peliculas/Duna (2021)/", ["2", "3"]), ("jedi", "peliculas/El regreso del Jedi (1983)/", ["2", "3"])]
LISTA = json.loads((B / "lista.json").read_text(encoding="utf-8")); C = 32 << 20; candado = threading.RLock()
def tope(m): return min(m["tam"] * .4, 12e9)  # peso maximo aceptado
FPS = {"nezha": 24}
# TANDA 2 («tanda.py 2», 01-01-2027): lista en tanda2.json; todos los audios; si queda en mas del 60 % o ahorra menos de 4 GB se salta; NO quita ninguna copia de la portatil: pueden ser la unica
DOS = [x["clave"] for x in json.loads((B / "tanda2.json").read_text(encoding="utf-8"))] if sys.argv[1:] == ["2"] else []
if DOS:
    LISTA = json.loads((B / "tanda2.json").read_text(encoding="utf-8")); PELIS = [(x["clave"], x["ruta"], x["audios"]) for x in LISTA]; FPS = {x["clave"]: x["fps"] for x in LISTA}
    def tope(m): return min(m["tam"] * .6, m["tam"] - 4e9, 12e9)  # decision de la ventana PADRE (01-01-2027): pasa con 60 % o menos y si ahorra 4 GB o mas; la calidad no cambia
# Lectura con la tarjeta: solo la que se comprobo cuadro por cuadro igual a la del procesador (01-01-2027, 7 trozos, 3.360 cuadros)
def lee_con(k): return ["-hwaccel", "cuda"] if k == "marcianos" else []
class Parar(Exception): pass
class Apartar(Exception): pass

def di(t):
    l = time.strftime("%d-%m %H:%M:%S ") + t; print(l, flush=True)
    with candado, open(B / "tanda.txt", "a", encoding="utf-8") as f: f.write(l + "\n")
def avance(quien, t): (B / f"avance_{quien}.txt").write_text(time.strftime("%H:%M:%S ") + t + "\n", encoding="utf-8")
def mira(d):
    if (B / "PARAR").exists(): raise Parar()
    if (d / "SALTAR").exists(): raise Apartar("saltada a mano")
def est(k, **c):  # lee y, si hay cambios, guarda el estado de una pelicula
    with candado:
        p = B / k / "estado.json"; e = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        if c: e.update(c); q = p.with_suffix(".tmp"); q.write_text(json.dumps(e, ensure_ascii=False, indent=1), encoding="utf-8"); os.replace(q, p)
        return e
def nas(c, entrada=None):
    r = s.run(SSH + [c], input=entrada, stdin=None if entrada else s.DEVNULL, capture_output=True); return r.returncode, r.stdout.decode("utf-8", "replace").strip()
def libre_nas(): return int(nas("df -B1 --output=avail /volume1 | tail -1")[1])
def corre(c, d, quien="", dur=0, que=""):  # corre ffmpeg en d, con el regulador; devuelve (cuadros, lineas de error)
    err = d / f"err_{threading.get_ident()}.txt"; t0 = u = time.time(); cu = 0
    with open(err, "w", encoding="utf-8") as g:
        p = s.Popen(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-progress", "pipe:1"] + c, cwd=d, stdin=s.DEVNULL, stdout=s.PIPE, stderr=g, text=True, encoding="utf-8", errors="replace", creationflags=0x4000)
        threading.Thread(target=regulador_pc.regular, args=([p.pid],), kwargs={"terminado": lambda: p.poll() is not None}, daemon=True).start()
        try:
            for l in p.stdout:
                mira(d)
                if l.startswith("frame="): cu = int(l[6:])
                elif l.startswith("progress=") and dur and cu and time.time() - u > 15:  # por cuadros: out_time se congela con los subtitulos
                    u = time.time(); x = cu / FPS.get(d.name, 24000 / 1001); v = x / (u - t0); avance(quien, f"{d.name}: {que} {x/dur*100:.0f} % | {v:.1f}x | faltan {(dur-x)/max(v,.01)/60:.0f} min")
        except BaseException: p.kill(); p.wait(); raise
        p.wait()
    e = [x for x in err.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip() and "monotonically" not in x]; err.unlink()
    if p.returncode: raise RuntimeError(f"ffmpeg fallo en {que}: " + " ".join(e)[-300:])
    return cu, e
def sonda(f, *x): return s.run(["ffprobe", "-v", "error", *x, str(f)], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
def pistas(f): return json.loads(sonda(f, "-print_format", "json", "-show_format", "-show_streams"))
def huella(f, d):
    h = hashlib.sha256(); vac = 0; cero = bytes(65536)
    with open(f, "rb") as g:
        while b := g.read(4 << 20): mira(d); h.update(b); vac += sum(b[i:i + 65536] == cero for i in range(0, len(b), 65536)) if cero[:4096] in b else 0
    return h.hexdigest(), vac

def traer(k, m):
    d = B / k; o = d / "original.mkv"; r = V + m["ruta"]; tam = m["tam"]; e = est(k); fallos = 0
    if not e.get("huella"):
        while (ya := o.stat().st_size // C * C if o.exists() and o.stat().st_size < tam else tam if o.exists() else 0) < tam:
            if shutil.disk_usage(B).free - (tam - ya) < 60e9 + sum(tope(M[x]) for x in M if not (est(x).get("convertida") or est(x).get("apartada")) and (not DOS or x == k or (B / x / "original.mkv").exists())): avance("copia", f"{k}: espero espacio"); mira(d); time.sleep(60); continue
            t0 = u = time.time(); n = ya; p = s.Popen(SSH + [f"dd if={shlex.quote(r)} bs=32M skip={ya // C} 2>/dev/null"], stdin=s.DEVNULL, stdout=s.PIPE)
            try:
                with open(o, "r+b" if o.exists() else "wb") as g:
                    g.seek(ya); g.truncate()
                    while b := p.stdout.read(1 << 20):
                        g.write(b); n += len(b)
                        if time.time() - u > 10: u = time.time(); mira(d); v = (n - ya) / (u - t0); avance("copia", f"{k}: {n/1e9:.1f} de {tam/1e9:.1f} GB | {v/1e6:.0f} MB/s | faltan {(tam-n)/v/60:.0f} min")
            finally: p.kill(); p.wait()
            if n < tam:
                fallos = 0 if n - ya > 1e9 else fallos + 1; di(f"{k}: copia cortada en {n/1e9:.1f} GB, reintento")
                if fallos > 20: raise RuntimeError("la copia se corta siempre")
                time.sleep(15)
        avance("copia", f"{k}: comparando huella"); q = s.Popen(SSH + [f"nice -n 19 sha256sum {shlex.quote(r)}"], stdin=s.DEVNULL, stdout=s.PIPE)
        hl, vac = huella(o, d); hn = q.communicate()[0].decode("utf-8", "replace").split()
        if not hn: raise RuntimeError("el NAS no dio la huella")
        if hn[0].lstrip("\\") != hl: o.rename(d / "original_MALA.mkv"); raise RuntimeError("huella distinta: se copia de nuevo")
        est(k, huella=hl, vacios_64k=vac); di(f"{k}: copiada, huella igual, tramos vacios de 64 KB: {vac}")
def revisar(k, m):
    d = B / k
    if not est(k).get("cuadros"):  # lectura completa: cuadros, danos y luz por tramo
        cu, er = corre([*lee_con(k), "-i", "original.mkv", "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "null", "-", "-map", "0:v:0", "-vf", "select=not(mod(n\\,120)),scale=320:-2,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=luz.txt", "-fps_mode", "passthrough", "-f", "null", "-"], d, "danos", m["dur"], "buscando danos")
        (d / "danos.txt").write_text("\n".join(er), encoding="utf-8"); est(k, cuadros=cu, danos=len(er)); di(f"{k}: {cu} cuadros, avisos de dano en la original: {len(er)}")

def video(q): return ["-c:v", "hevc_nvenc", "-preset", "p5", "-tune", "uhq", "-profile:v", "main10", "-pix_fmt", "p010le", "-rc", "vbr", "-cq", str(q), "-b:v", "0", "-maxrate", "60M", "-bufsize", "120M", "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32", "-bf", "4", "-b_ref_mode", "middle", "-multipass", "fullres",
                         "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
def parecido(d, a, b, log):  # a y b: opciones de entrada de la version y de la original
    # mismo reloj en las dos: con relojes distintos el redondeo comparaba cada cuadro con el anterior (Watchmen, 01-01: 64 en vez de 97)
    g = "settb=1/24000,setpts=N*1000,format=yuv420p10le"; corre([*a, *b, "-lavfi", f"[0:v]{g}[a];[1:v]{g}[b];[a][b]libvmaf=n_threads=10:n_subsample=4:log_fmt=json:log_path={log}", "-an", "-sn", "-f", "null", "-"], d, que="parecido")
    return [(x["metrics"]["vmaf"], x["frameNum"]) for x in json.loads((d / log).read_text())["frames"]]
PTS = {}
def arranque(d, t):  # mismo numero de cuadro en las dos, contado desde el comienzo: un salto fijo comparaba cuadros corridos (Jedi, 01-01: 48 en vez de 94)
    if d.name not in PTS: PTS[d.name] = [sorted(float(x) for x in re.findall(r"^[\d.]+", sonda(d / f, "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0"), re.M)) for f in ("liviana.mkv", "original.mkv")]
    l, o = PTS[d.name]; n = next(i for i, x in enumerate(o) if x >= t)
    if len(l) != len(o) or abs(l[n] - o[n]) > .1: raise Apartar(f"los cuadros no calzan: {len(l)} y {len(o)}, {l[n]:.3f} y {o[n]:.3f}")
    return [["-ss", f"{max(0, x[n] - (x[n] - x[n-1]) * .4):.4f}", "-t", "20", "-i"] for x in (l, o)]
def resumen(v): v = sorted(v); return sum(v) / len(v), v[len(v) // 100]
def escenas(d, dur):  # 6 repartidas, 2 de mas peso y 2 oscuras, de 20 s
    L = [("rep", dur * (i + .5) / 6) for i in range(6)]; pes, luz, t = {}, {}, 0
    for l in sonda(d / "original.mkv", "-select_streams", "v:0", "-show_entries", "packet=pts_time,size", "-of", "csv=p=0").splitlines():
        x = l.split(",")
        try: w = int(float(x[0]) // 20); pes[w] = pes.get(w, 0) + int(x[1])
        except (ValueError, IndexError): pass
    for l in (d / "luz.txt").read_text().splitlines():
        if m := re.search(r"pts_time:([\d.]+)", l): t = float(m[1])
        elif "YAVG=" in l: luz.setdefault(int(t // 20), []).append(float(l.split("=")[1]))
    den = [w for w in pes if .04 * dur < w * 20 < .9 * dur]; osc = sorted((w for w in den if w in luz), key=lambda w: sum(luz[w]) / len(luz[w]))
    for nom, orden in (("peso", sorted(den, key=lambda w: -pes[w])), ("osc", osc[len(osc) // 20:])):
        for w in orden:
            if sum(n == nom for n, _ in L) == 2: break
            if all(abs(w * 20 - t) > 60 for _, t in L): L.append((nom, w * 20.0))
    return L
def probar(k, m, auds):
    d = B / k; dur = m["dur"]; L = est(k).get("escenas") or est(k, escenas=escenas(d, dur))["escenas"]; R = est(k).get("pruebas", {}); o = d / "original.mkv"
    if "otros" not in est(k):  # peso de audios y subtitulos que quedan, medido en la original
        x = {}; idx = [int(a.strip("n")) for a in auds] + [p["index"] for p in pistas(o)["streams"] if p["codec_type"] == "subtitle"]
        for l in sonda(o, "-show_entries", "packet=stream_index,size", "-of", "csv=p=0").splitlines():
            p = l.split(",")
            if p[0].isdigit() and int(p[0]) in idx: x[int(p[0])] = x.get(int(p[0]), 0) + int(p[1])
        for a in auds:
            if a.endswith("n"): x[int(a[:-1])] = min(x[int(a[:-1])], int(dur * 1536000 / 8))
        est(k, otros=sum(x.values()))
    if not est(k).get("corta"):  # prueba corta: 6 trozos repartidos con la calidad aprobada; si ni asi baja al tope, no se gastan horas (Watchmen, 01-01)
        (d / "m").mkdir(exist_ok=True); pb = 0; J6 = [(i, t) for i, (nom, t) in enumerate(L) if nom == "rep"]
        for i, t in J6: avance("video", f"{k}: prueba corta de peso, trozo {i+1} de {len(J6)}"); corre(["-ss", f"{t:.3f}", "-t", "20", "-i", "original.mkv", "-map", "0:v:0", "-an", "-sn", "-map_chapters", "-1", "-fps_mode", "passthrough", *video(24), f"m/c_{i}.mkv"], d, que="prueba corta"); pb += (d / f"m/c_{i}.mkv").stat().st_size
        g = (pb / (20 * len(J6)) * dur + est(k)["otros"]) / 1e9; fps = round(est(k)["cuadros"] / dur, 1); x = f"{g:.1f} GB ({g*1e9/m['tam']*100:.0f} % de la original), {fps} cuadros por segundo"; di(f"{k}: prueba corta: {x}")
        if g * 1e9 > tope(m): raise Apartar(f"no conviene (pide 60 % o menos y ahorrar 4 GB): quedaria en {x}")
        est(k, corta=x)
    def una(q):
        if str(q) in R: return R[str(q)]["bien"]
        todo, peso = [], 0; (d / "m").mkdir(exist_ok=True); peor = (101, "")
        for i, (nom, t) in enumerate(L):
            avance("video", f"{k}: prueba CQ {q}, trozo {i+1} de {len(L)}"); f = f"m/{q}_{i}.mkv"; ent = ["-ss", f"{t:.3f}", "-t", "20", "-i", "original.mkv"]
            corre([*lee_con(k), *ent, "-map", "0:v:0", "-an", "-sn", "-map_chapters", "-1", "-fps_mode", "passthrough", *video(q), f], d, que="prueba"); v = parecido(d, ["-i", f], ent, f"v_{q}_{i}.json")
            todo += [a for a, _ in v]; peso += (d / f).stat().st_size if nom == "rep" else 0; a, n = min(v); peor = min(peor, (a, f"trozo {i} ({nom}, {t/60:.1f} min) cuadro {n}"))
        pr, p1 = resumen(todo); gb = (peso / 120 * dur + est(k)["otros"]) / 1e9; R[str(q)] = dict(prom=round(pr, 2), peor1=round(p1, 2), gb=round(gb, 2), bien=pr >= 93 and p1 >= 85, peor=peor); est(k, pruebas=R)
        di(f"{k}: CQ {q}: parecido {pr:.1f}, peor 1 % {p1:.1f}, {gb:.1f} GB ({gb*1e9/m['tam']*100:.0f} %) {'cumple' if R[str(q)]['bien'] else 'NO cumple'}"); return R[str(q)]["bien"]
    if una(24): q = 24  # no mas apretada que la que Ronald aprobo en su tele: con 26 el humo de Ne Zha mostro bloques aunque los numeros cumplian
    else:
        q = next((q for q in (22, 20, 18) if una(q)), None)
        if q is None: raise Apartar("ni con CQ 18 llega al parecido pedido")
        if una(q + 1): q += 1
    gb = R[str(q)]["gb"]; est(k, cq=q)
    if gb * 1e9 > tope(m): raise Apartar(f"cumple con CQ {q}, pero pesaria {gb:.1f} GB, mas del tope de {tope(m)/1e9:.1f}")
    di(f"{k}: ELEGIDO CQ {q}, unos {gb:.1f} GB")
    i = int(re.search(r"trozo (\d+)", R[str(q)]["peor"][1])[1]); n = int(R[str(q)]["peor"][1].split()[-1]); t = L[i][1]; f = f"select=eq(n\\,{n})"  # foto del peor cuadro: arriba la original
    corre(["-ss", f"{t:.3f}", "-t", "20", "-i", "original.mkv", "-i", f"m/{q}_{i}.mkv", "-lavfi", f"[0:v]{f}[a];[1:v]{f}[b];[a][b]vstack", "-frames:v", "1", "-fps_mode", "passthrough", "peor.png"], d, que="foto")

def peso_antes(k, m, auds):  # mide el peso final con 6 trozos traidos del NAS, antes de copiar la pelicula entera
    d = B / k; e = est(k); o = d / "original.mkv"; dur = m["dur"]; t = d / "t"; r = V + m["ruta"]
    if e.get("previa") or e.get("huella") or e.get("cq") or (o.exists() and o.stat().st_size == m["tam"]): return
    shutil.rmtree(t, ignore_errors=True); t.mkdir(exist_ok=True)
    try:
        pb = 0; cub = 0.0; x = {}; idx = None
        for i in range(6):
            T = dur * (i + .5) / 6; f = t / f"trozo_{i}.mkv"; mira(d); avance("copia", f"{k}: peso con trozos, trayendo {i+1} de 6")
            with open(f, "wb") as g:
                p = s.Popen(SSH + [f"nice -n 19 /var/packages/CodecPack/target/bin/ffmpeg41 -v error -nostdin -copyts -ss {T:.3f} -i {shlex.quote(r)} -map 0 -map -0:d -map -0:t -c copy -to {T + 26:.3f} -f matroska -"], stdin=s.DEVNULL, stdout=g, stderr=s.DEVNULL)
                try:
                    while True:
                        try: p.wait(2); break
                        except s.TimeoutExpired: mira(d)
                except BaseException: p.kill(); p.wait(); raise
            if p.returncode or not f.exists() or f.stat().st_size == 0: raise RuntimeError(f"trozo {i} vacio o cortado (codigo {p.returncode})")
            st = float(sonda(f, "-show_entries", "format=start_time", "-of", "csv=p=0").strip().strip(","))  # comienzo del archivo: desde ahi cuenta -ss
            if st > T: st = T  # start_time mayor que T: -ss 0
            ss = T - st; c = f"t/c_{i}.mkv"; avance("copia", f"{k}: peso con trozos, codificando {i+1} de 6")
            corre(["-ss", f"{ss:.3f}", "-t", "20", "-i", f"t/trozo_{i}.mkv", "-map", "0:v:0", "-an", "-sn", "-map_chapters", "-1", "-fps_mode", "passthrough", *video(24), c], d, que="peso con trozos")
            pb += (d / c).stat().st_size
            if idx is None:  # audios que quedan y todos los subtitulos, segun las pistas del trozo
                P = pistas(f)["streams"]; idx = [int(a.strip("n")) for a in auds]
                for j in idx:
                    if not any(q["index"] == j and q["codec_type"] == "audio" for q in P): raise RuntimeError(f"la pista {j} del trozo no es audio: cambio el orden")
                idx += [q["index"] for q in P if q["codec_type"] == "subtitle"]
            fin = min(T + 26, dur); cub += max(fin - st, .1)
            for l in sonda(f, "-show_entries", "packet=stream_index,size,pts_time", "-of", "csv=p=0").splitlines():
                q = l.split(",")
                try: n, pt, sz = int(q[0]), float(q[1]), int(q[2])
                except (ValueError, IndexError): continue
                if n in idx and st - .01 <= pt < fin + .01: x[n] = x.get(n, 0) + sz
            mira(d)
        for a in auds:
            j = int(a.strip("n"))
            if a.endswith("n"): x[j] = min(x.get(j, 0) / cub * dur, dur * 1536000 / 8)
            else: x[j] = x.get(j, 0) / cub * dur
        otros = sum(v / cub * dur if n not in [int(a.strip("n")) for a in auds] else v for n, v in x.items())
        g = (pb / 120 * dur + otros) / 1e9; fps = round(m["fps"], 1); y = f"{g:.1f} GB ({g*1e9/m['tam']*100:.0f} % de la original), {fps} cuadros por segundo"; di(f"{k}: peso con trozos: {y}")
        if g * 1e9 > tope(m): raise Apartar(f"no conviene (pide 60 % o menos y ahorrar 4 GB): quedaria en {y} | medido con trozos, sin copiarla")
        est(k, previa=y)
    finally: shutil.rmtree(t, ignore_errors=True)
def convertir(k, m, auds):
    d = B / k; e = est(k); dur = m["dur"]; f = d / "liviana.mkv"
    if not e.get("controlada"):
        if not e.get("convertida"):
            c = [*lee_con(k), "-i", "original.mkv", "-map", "0:v:0"]
            for a in auds: c += ["-map", "0:" + a.strip("n")]
            c += ["-map", "0:s?", "-map_metadata", "0", "-map_chapters", "0", "-fps_mode", "passthrough", *video(e["cq"]), "-c:a", "copy", "-c:s", "copy", "-disposition:a", "0", "-disposition:a:0", "default", "-max_muxing_queue_size", "9999"]
            for i, a in enumerate(auds):
                if a.endswith("n"): c += [f"-bsf:a:{i}", "dca_core"]
            _, er = corre(c + ["liviana.mkv"], d, "video", dur, "convirtiendo"); est(k, convertida=time.strftime("%H:%M"), avisos_conv=len(er)); (d / "avisos.txt").write_text("\n".join(er), encoding="utf-8")
        o, n = pistas(d / "original.mkv")["streams"], pistas(f); g = lambda p: (p["codec_name"], p.get("channels"), {a.lower(): b for a, b in p.get("tags", {}).items()}.get("language"))
        quiero = [g(next(p for p in o if p["index"] == int(a.strip("n")))) for a in auds] + [g(p) for p in o if p["codec_type"] == "subtitle"]; hay = [g(p) for p in n["streams"] if p["codec_type"] != "video"]
        norm = lambda L: [(a, None if "pgs" in a or a == "subrip" else min(b or 0, 6), c) for a, b, c in L]
        cu, er = corre(["-hwaccel", "cuda", "-i", "liviana.mkv", "-map", "0:v:0", "-map", "0:a", "-fps_mode", "passthrough", "-f", "null", "-"], d, "video", dur, "controlando"); (d / "errores.txt").write_text("\n".join(er), encoding="utf-8")
        v = []; por = []
        for i in range(5):
            tl, to = arranque(d, dur*(i+.7)/5.6); x = [a for a, _ in parecido(d, [*tl, "liviana.mkv"], [*to, "original.mkv"], f"final_{i}.json")]; v += x; por.append("%.1f/%.1f" % resumen(x))
        pr, p1 = resumen(v); df = float(n["format"]["duration"]); tam = f.stat().st_size; mal = []
        if norm(quiero) != norm(hay): mal.append(f"pistas distintas: {hay}")
        if abs(df - dur) > .6: mal.append(f"dura {df:.2f} y no {dur:.2f}")
        if abs(cu - est(k)["cuadros"]) > 1: mal.append(f"{cu} cuadros y no {est(k)['cuadros']}")
        if len(er) > est(k)["danos"] + 3: mal.append(f"{len(er)} errores al abrirla entera")
        if pr < 90: mal.append(f"parecido {pr:.1f}")
        if tam > tope(m) * 1.05: mal.append(f"pesa {tam/1e9:.1f} GB, mas del tope")
        est(k, tam=tam, vmaf=[round(pr, 2), round(p1, 2)], por=por, errores=len(er), cuadros_final=cu, dur_final=df); di(f"{k}: control: {tam/1e9:.2f} GB, parecido {pr:.1f}, peor 1 % {p1:.1f}, tramos {por}, errores {len(er)}, fallas {mal}")
        if mal: raise Apartar("no paso el control: " + "; ".join(mal))
        est(k, controlada=huella(f, d)[0])

def subir(k, m):
    d = B / k; f = d / "liviana.mkv"; tam = f.stat().st_size; car, arch = m["ruta"].rsplit("/", 1); nom = car.split("/")[-1]; base = V + car + "/" + nom + " - LIVIANA"; Q = shlex.quote
    ya = nas(f"test -e {Q(base + '.mkv')}")[0] == 0  # se corto despues de ponerle el nombre final: si es la misma, solo falta anotarla
    if ya:
        h = nas(f"nice -n 19 sha256sum {Q(base + '.mkv')}")[1].split()
        if not h: raise RuntimeError("el NAS no dio la huella")
        if h[0].lstrip("\\") != est(k)["controlada"]: raise Apartar("ya existe ese nombre en el NAS")
    if not ya and libre_nas() - tam < 75e9: est(k, espera="lista en la portatil; no se sube para no bajar de 75 GB libres en el NAS"); di(f"{k}: NO SUBO, el NAS bajaria de 75 GB"); return
    for _ in range(0 if ya else 5):
        mira(d); p = s.Popen(SSH + [f"cat > {Q(base + '.subiendo')}"], stdin=s.PIPE); n = 0; t0 = u = time.time()
        try:
            with open(f, "rb") as g:
                while b := g.read(4 << 20):
                    p.stdin.write(b); n += len(b)
                    if time.time() - u > 10: u = time.time(); mira(d); avance("subida", f"{k}: subiendo {n/1e9:.1f} de {tam/1e9:.1f} GB | {n/(u-t0)/1e6:.0f} MB/s")
            p.stdin.close()
        except OSError: pass
        except BaseException: p.kill(); p.wait(); nas(f"rm -f {Q(base + '.subiendo')}"); raise
        p.wait(); avance("subida", f"{k}: comparando huella en el NAS"); h = nas(f"nice -n 19 sha256sum {Q(base + '.subiendo')}")[1].split()
        if h and h[0].lstrip("\\") == est(k)["controlada"]: break
        time.sleep(30)
    else:
        if not ya: raise RuntimeError("no logre subirla igual; quedo «.subiendo» en su carpeta")
    viejo = nas(f"cat {Q(V + car + '/' + arch.rsplit('.', 1)[0] + '.nfo')} 2>/dev/null")[1]; ids = re.findall(r"<uniqueid[^>]*>[^<]*</uniqueid>", viejo) or re.findall(r"<(?:tmdbid|imdbid)>[^<]*</(?:tmdbid|imdbid)>", viejo)
    t, a = re.match(r"(.*) \((\d{4})\)$", nom).groups(); esc = lambda x: x.replace("&", "&amp;").replace("<", "&lt;")
    nfo = "\n".join(['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', "<movie>", f"  <title>{esc(t)} - LIVIANA</title>", f"  <year>{a}</year>", *("  " + x for x in ids), "  <lockedfields>Name</lockedfields>", "</movie>", ""])
    nas(f"cat > {Q(base + '.nfo')}", nfo.encode()); r, l = nas(("" if ya else f"mv -n {Q(base + '.subiendo')} {Q(base + '.mkv')} && ") + f"stat -c %s {Q(base + '.mkv')} {Q(V + m['ruta'])}")
    if l.split() != [str(tam), str(m["tam"])]: raise RuntimeError("no cuadra el listado del NAS: " + l)
    est(k, subida=time.strftime("%d-%m %H:%M"), ids=len(ids), espera=""); di(f"{k}: EN EL NAS, {tam/1e9:.2f} GB de {m['tam']/1e9:.1f}; fichas {len(ids)}; libres {libre_nas()/1e9:.0f} GB")

def anotar():  # tabla de avance dentro de PLAN_COMPRESION.md
    I, F = ("<!-- TANDA2 INICIO -->", "<!-- TANDA2 FIN -->") if DOS else ("<!-- TANDA INICIO -->", "<!-- TANDA FIN -->"); fil = []
    for k, r, _ in PELIS:
        e = est(k); m = M[k]; pr = e.get("pruebas", {}).get(str(e.get("cq")), {})
        paso = "EN EL NAS " + e["subida"] if e.get("subida") else "APARTADA: " + e["apartada"] if e.get("apartada") else "FALLA: " + e["falla"] if e.get("falla") else e.get("espera") or ("convertida" if e.get("convertida") else f"elegido CQ {e['cq']}" if e.get("cq") else "copiada" if e.get("huella") else "por copiar")
        fil.append(f"| {r.split('/')[1]} | {m['tam']/1e9:.1f} | {e['tam']/1e9:.1f} | {e.get('cq','')} | {'/'.join(map(str,e.get('vmaf',[])))} | {pr.get('prom','')}/{pr.get('peor1','')} | {e.get('danos','')} | {paso} |" if e.get("tam") else f"| {r.split('/')[1]} | {m['tam']/1e9:.1f} |  | {e.get('cq','')} |  | {pr.get('prom','')}/{pr.get('peor1','')} | {e.get('danos','')} | {paso} |")
    t = "\n".join([I, f"## TANDA {2 if DOS else 1} «LIVIANA» (avance automatico, " + time.strftime("%d-%m-%Y %H:%M") + ")", "Programa: herramientas_compresion/tanda.py; trabajo en la portatil: AppData/Local/Temp/pelis8 (tanda.txt). Para seguir si se corto: correr tanda.py otra vez (la 2: tanda.py 2). No borra ninguna original.", "", "| Pelicula | Original GB | Liviana GB | CQ | Parecido final (prom/peor 1 %) | En la prueba dificil | Avisos de dano | Estado |", "|---|---|---|---|---|---|---|---|", *fil, F])
    with candado:
        x = PLAN.read_text(encoding="utf-8"); x = re.sub(re.escape(I) + ".*?" + re.escape(F), lambda _: t, x, flags=re.S) if I in x else x.rstrip() + "\n\n" + t + "\n"; q = PLAN.with_suffix(".tmp"); q.write_text(x, encoding="utf-8"); os.replace(q, PLAN)

M = {k: next(m for m in LISTA if m["ruta"].startswith(r)) for k, r, _ in PELIS}
def intenta(k, f, *a):  # tres intentos; True si salio bien
    for n in range(3):
        try: f(k, M[k], *a); est(k, falla=""); return True
        except Parar: raise
        except Apartar as x: est(k, apartada=str(x)); di(f"{k}: APARTADA: {x}"); return False
        except Exception as x: est(k, falla=f"{type(x).__name__}: {x}"[:300]); di(f"{k}: FALLA {n+1} en {f.__name__}: {type(x).__name__}: {x}"); time.sleep(30)
    return False
if __name__ == "__main__":
    unico = socket.socket()
    try: unico.bind(("127.0.0.1", 47318))
    except OSError: sys.exit("ya esta corriendo")
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # no dormirse mientras viva este programa
    for k, _, _ in PELIS: (B / k).mkdir(exist_ok=True); est(k, inicio=est(k).get("inicio") or time.strftime("%d-%m %H:%M"))
    traida = {k: threading.Event() for k in M}; en_disco = {k: threading.Event() for k in M}; bien = {}; copiada = {}
    def copias():
        try:
            for k, _, auds in PELIS:
                copiada[k] = bool(est(k).get("apartada") or est(k).get("subida")) or (intenta(k, peso_antes, auds) or not est(k).get("apartada")) and intenta(k, traer); en_disco[k].set(); anotar()
        except Parar: pass
        finally: [x.set() for x in en_disco.values()]
    def revisiones():
        try:
            for k, _, _ in PELIS:
                en_disco[k].wait(); mira(B / "x")
                bien[k] = bool(est(k).get("apartada") or est(k).get("subida")) or bool(copiada.get(k)) and intenta(k, revisar); traida[k].set()
        except Parar: pass
        finally: [x.set() for x in traida.values()]
    cola = queue.Queue(); parada = threading.Event()
    def subidas():  # fila propia, de a una: la tarjeta sigue con la otra pelicula mientras esta sube
        try:
            while (k := cola.get()) is not None: mira(B / "x"); intenta(k, subir); anotar(); di(f"{k}: FIN")
        except Parar: parada.set()
    h = threading.Thread(target=copias, daemon=True); h.start(); h2 = threading.Thread(target=revisiones, daemon=True); h2.start(); h3 = threading.Thread(target=subidas, daemon=True); h3.start(); anotar()
    try:
        for k, _, auds in PELIS:
            traida[k].wait(); mira(B / "x")
            if not bien.get(k) or est(k).get("apartada") or est(k).get("subida"): continue
            if (est(k).get("cq") or intenta(k, probar, auds)) and not est(k).get("apartada"):
                anotar()
                if intenta(k, convertir, auds): anotar(); cola.put(k); continue  # el FIN lo dice la fila de subida
            anotar(); di(f"{k}: FIN")
        cola.put(None); h3.join()
        if parada.is_set(): raise Parar()
        di("TANDA TERMINADA")
    except Parar: di("PARADA a pedido"); cola.put(None); h.join(60); h2.join(60); h3.join(900)  # si ya compara la huella en el NAS, la deja terminar
    anotar()
