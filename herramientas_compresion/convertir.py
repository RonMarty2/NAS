# Convierte, verifica y mide VMAF de la copia local de Duro de matar (1988).
import hashlib, json, math, os, re, subprocess, sys, threading, time
from pathlib import Path
A = Path(__file__).parent; os.chdir(A)
N, F = "Duro de matar (1988) 1080p DTSHD-MA.mkv", "Duro de matar (1988) 1080p HEVC CQ19 DTSHD-MA.mkv"
C, TAM, CUADROS, DUR = 32 << 20, 44593879056, 190138, 7930.56
SSH = ["ssh", "-i", str(Path.home() / ".ssh/id_ed25519_nas"), "-o", "BatchMode=yes", "-o", "ServerAliveInterval=15", "-o", "StrictHostKeyChecking=yes", "-o", "HostKeyAlias=100.112.204.87", "RND261190@192.168.100.216"]
sys.path.insert(0, "C:/Users/lmigu/SynologyDrive/_AGENTES_CENTRAL/herramientas"); import regulador_pc
# Registra mensaje con hora en pantalla y en convertir.txt.
def di(t):
    s = f"[{time.strftime('%H:%M:%S')}] {t}"
    print(s, flush=True)
    with open("convertir.txt", "a", encoding="utf-8") as f: f.write(s + "\n")
# Detiene el proceso si existe el archivo PARAR.
def parar():
    if Path("PARAR").exists(): di("CANCELADO"); sys.exit(3)
# Regula la carga del subproceso en un hilo daemon.
def suave(p):
    threading.Thread(target=regulador_pc.regular, args=([p.pid],), kwargs={"terminado": lambda: p.poll() is not None}, daemon=True).start()
    return p
# Calcula SHA-256 leyendo de a 8 MB y revisando PARAR.
def huella(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        while b := f.read(8 << 20): parar(); h.update(b)
    return h.hexdigest()
# Obtiene metadatos JSON con ffprobe y normaliza etiquetas.
def sonda(ruta):
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", ruta], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
def tags(s): return {k.lower(): v for k, v in s.get("tags", {}).items()}
# 1. Esperar a que copiar.json complete todos los trozos.
meta, tope = math.ceil(TAM / C), time.monotonic() + 5 * 3600
while True:
    parar()
    try:
        datos = json.loads(Path("copiar.json").read_text(encoding="utf-8"))
        if isinstance(datos, list) and len(datos) >= meta: break
    except (OSError, ValueError): pass
    if time.monotonic() > tope: di("FALLA: tiempo agotado esperando copiar.json"); sys.exit(1)
    time.sleep(10)
time.sleep(5); parar()
# 2. Comprobar tamaño y huella local en paralelo con el NAS.
if not Path("igual.txt").exists():
    if not Path(N).exists() or Path(N).stat().st_size != TAM: di("FALLA: tamaño local distinto de TAM"); sys.exit(1)
    p = subprocess.Popen(SSH + [f"nice -n 19 sha256sum '/volume1/video/peliculas/Duro de matar (1988)/{N}'"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        hl = huella(N)
        while p.poll() is None: parar(); time.sleep(1)
    except SystemExit: p.kill(); raise
    out, err = p.communicate()
    hr = out.split()[0].lower() if p.returncode == 0 and out.split() else ""
    if hl != hr or Path(N).stat().st_size != TAM: di(f"FALLA: huella distinta local={hl} nas={hr} {err.strip()}"); sys.exit(1)
    Path("igual.txt").write_text(hl + "\n", encoding="utf-8")
# 3. Convertir con ffmpeg NVENC HEVC 10-bit e informar avance cada 15 s.
cmd_conv = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-progress", "pipe:1", "-c:v", "h264_cuvid", "-i", N, "-map", "0:v:0", "-map", "0:1", "-map", "0:3", "-map", "0:s", "-map_metadata", "0", "-map_chapters", "0", "-fps_mode", "passthrough", "-c:v", "hevc_nvenc", "-preset", "p7", "-tune", "hq", "-profile:v", "main10", "-pix_fmt", "p010le", "-rc", "vbr", "-cq", "19", "-b:v", "0", "-maxrate", "60M", "-bufsize", "120M", "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32", "-bf", "4", "-b_ref_mode", "middle", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv", "-c:a", "copy", "-c:s", "copy", "-max_muxing_queue_size", "9999", F]
t0, ult = time.monotonic(), 0.0
with open("ffmpeg_err.txt", "w", encoding="utf-8") as ef:
    p = suave(subprocess.Popen(cmd_conv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=ef, text=True, encoding="utf-8", errors="replace", creationflags=0x4000))
    for ln in p.stdout:
        if Path("PARAR").exists(): p.kill(); p.wait(); parar()
        if ln.startswith("out_time_us="):
            v, ahora = ln.split("=", 1)[1].strip(), time.monotonic()
            if v.isdigit() and ahora - ult >= 15:
                seg = int(v) / 1e6; vel = seg / max(ahora - t0, 1e-3)
                falta = max(DUR - seg, 0) / vel / 60 if vel > 0 else 0
                gb = Path(F).stat().st_size / (1 << 30) if Path(F).exists() else 0
                di(f"convirtiendo {min(seg / DUR * 100, 100):.1f} % | {vel:.2f} x | faltan {falta:.1f} min | {gb:.2f} GB")
                ult = ahora
    p.wait()
if p.returncode != 0: di("FALLA ffmpeg: " + Path("ffmpeg_err.txt").read_text(encoding="utf-8", errors="replace")[-400:].strip()); sys.exit(1)
# 4. Controlar pistas con ffprobe y decodificar F entera para contar cuadros y errores.
jn, jf = sonda(N), sonda(F)
dur_f = float(jf["format"]["duration"])
aud = lambda ss: [(s.get("codec_name"), tags(s).get("language"), s.get("channels"), tags(s).get("title")) for s in ss]
sub = lambda ss: [(s.get("codec_name"), tags(s).get("language")) for s in ss]
aud_n, aud_f = aud([s for s in jn["streams"] if s.get("index") in (1, 3)]), aud([s for s in jf["streams"] if s.get("codec_type") == "audio"])
sub_n, sub_f = sub([s for s in jn["streams"] if s.get("codec_type") == "subtitle"]), sub([s for s in jf["streams"] if s.get("codec_type") == "subtitle"])
pistas_ok, cuadros, errores = (aud_f == aud_n and sub_f == sub_n), 0, 0
p = suave(subprocess.Popen(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-stats", "-hwaccel", "cuda", "-i", F, "-map", "0:v", "-map", "0:a", "-fps_mode", "passthrough", "-f", "null", "-"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=0x4000))
for ln in p.stderr:
    if Path("PARAR").exists(): p.kill(); p.wait(); parar()
    s = ln.strip()
    if not s: continue
    if m := re.search(r"\bframe=\s*(\d+)", s): cuadros = int(m.group(1))
    elif not s.startswith("size="): errores += 1; open("errores_copia.txt", "a", encoding="utf-8").write(s + "\n")
if p.wait() != 0: errores += 1
di(f"control: dur={dur_f:.2f}s cuadros={cuadros} errores={errores} pistas_ok={pistas_ok} audios={aud_f} subs={len(sub_f)} {sub_f}")
# 5. Medir parecido VMAF en 5 segmentos de 20 s.
vmafs = []
for ini in (600, 2400, 4200, 6000, 7300):
    parar(); lf = f"vf{ini}.json"
    filt = f"[0:v]setpts=N*1001/24000/TB,format=yuv420p10le[a];[1:v]setpts=N*1001/24000/TB,format=yuv420p10le[b];[a][b]libvmaf=n_threads=8:n_subsample=3:log_fmt=json:log_path={lf}"
    p = suave(subprocess.Popen(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-ss", str(ini), "-t", "20", "-i", F, "-ss", str(ini), "-t", "20", "-i", N, "-lavfi", filt, "-an", "-sn", "-f", "null", "-"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x4000))
    while p.poll() is None:
        if Path("PARAR").exists(): p.kill(); p.wait(); parar()
        time.sleep(1)
    if p.returncode != 0: di(f"FALLA vmaf {ini}"); sys.exit(1)
    vals = sorted(fr["metrics"]["vmaf"] for fr in json.loads(Path(lf).read_text(encoding="utf-8"))["frames"])
    vmafs.append((ini, sum(vals) / len(vals), vals[max(0, int(0.01 * (len(vals) - 1)))]))
# 6. Evaluar resultado final, guardar huella si pasa y emitir resumen.
bien = abs(dur_f - DUR) < 0.5 and CUADROS <= cuadros <= CUADROS + 1 and pistas_ok
if bien: Path("huella_copia.txt").write_text(huella(F) + "\n", encoding="utf-8")
tam_f = Path(F).stat().st_size
res = ", ".join(f"{ini}:{pm:.2f}/{p1:.2f}" for ini, pm, p1 in vmafs)
di(f"{'LISTA, FALTA MIRAR ERRORES' if bien else 'REVISAR'} | errores={errores} | tam={tam_f / (1 << 30):.2f} GB ({tam_f} B) | cuadros={cuadros} | vmaf(prom/p1)={res}")
