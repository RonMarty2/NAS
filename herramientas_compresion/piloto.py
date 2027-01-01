import ctypes, json, os, subprocess, sys, time

SRC = r"Y:\peliculas\Duro de matar (1988)\Duro de matar (1988) 1080p DTSHD-MA.mkv"
OUT = r"F:\compresion_temp\piloto_duro_de_matar"
NIVELES = [19, 22, 25, 28]
SEG = 60


SIN_VENTANA = subprocess.CREATE_NO_WINDOW
trabajado = 0.0


def jugando():
    o = subprocess.run(["tasklist", "/FI", "IMAGENAME eq dota2.exe", "/NH"], capture_output=True,
                       text=True, errors="replace", creationflags=SIN_VENTANA).stdout
    return "dota2.exe" in o.lower()


def esperar_sin_juego():
    """Si Dota esta abierto, espera hasta que lleve 60 s cerrado."""
    if not jugando():
        return
    print(time.strftime("%H:%M"), "PAUSA: Dota abierto", flush=True)
    libre = 0
    while libre < 60:
        time.sleep(5)
        libre = 0 if jugando() else libre + 5
    print(time.strftime("%H:%M"), "SIGUE: Dota cerrado", flush=True)


VRAM_MIN_MB = 2000


def vram_libre_mb():
    o = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True, errors="replace", creationflags=SIN_VENTANA).stdout
    return int(o.split()[0])


def esperar_tarjeta():
    """Espera a que la tarjeta tenga memoria libre (otro trabajo, como un modelo local, la puede llenar)."""
    if vram_libre_mb() >= VRAM_MIN_MB:
        return
    print(time.strftime("%H:%M"), "ESPERA: tarjeta ocupada por otro trabajo", flush=True)
    while vram_libre_mb() < VRAM_MIN_MB:
        time.sleep(30)
    print(time.strftime("%H:%M"), "SIGUE: tarjeta libre", flush=True)


def run(args, intento=1):
    global trabajado
    usa_tarjeta = "hevc_nvenc" in args
    esperar_sin_juego()
    if usa_tarjeta:
        esperar_tarjeta()
        esperar_sin_juego()
    t0, pausado = time.time(), 0.0
    p = subprocess.Popen(args, cwd=OUT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         encoding="utf-8", errors="replace",
                         creationflags=SIN_VENTANA | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    while True:
        try:
            out, err = p.communicate(timeout=2)
            break
        except subprocess.TimeoutExpired:
            if jugando():
                h = ctypes.c_void_p(int(p._handle))
                t = time.time()
                ctypes.windll.ntdll.NtSuspendProcess(h)
                try:
                    esperar_sin_juego()
                finally:
                    ctypes.windll.ntdll.NtResumeProcess(h)
                pausado += time.time() - t
    trabajado = time.time() - t0 - pausado
    if p.returncode:
        if usa_tarjeta and intento < 3:
            print(time.strftime("%H:%M"), "REINTENTO", intento + 1, args[-1], flush=True)
            time.sleep(30)
            return run(args, intento + 1)
        sys.exit("FALLO: " + " ".join(args) + "\n" + err[-2000:])
    return out


def probe(path):
    return json.loads(run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path]))


def frames(path):
    return int(run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0",
                    "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path]).strip().strip(","))


os.makedirs(OUT, exist_ok=True)
antes = os.stat(SRC)
info = probe(SRC)
dur = float(info["format"]["duration"])
audios = [s for s in info["streams"] if s["codec_type"] == "audio"]


def mbps(s):
    t = s.get("tags", {})
    return int(s.get("bit_rate") or t.get("BPS") or t.get("BPS-eng") or 0) / 1e6


for s in audios:
    t = s.get("tags", {})
    print("AUDIO", s["index"], s["codec_name"], t.get("language"), t.get("title", ""), round(mbps(s), 2))
video_bytes = antes.st_size - sum(mbps(s) * 1e6 / 8 * dur for s in audios)

res = {n: {"bytes": 0, "vmaf": [], "min": [], "p1": [], "seg": 0.0, "frames": 0} for n in NIVELES}
ref_bytes = 0
for i, frac in enumerate((0.15, 0.45, 0.75), 1):
    ref = f"ref{i}.mkv"
    run(["ffmpeg", "-y", "-v", "error", "-ss", str(int(dur * frac)), "-i", SRC, "-t", str(SEG),
         "-map", "0:v:0", "-c", "copy", ref])
    n_ref = frames(ref)
    ref_bytes += os.path.getsize(os.path.join(OUT, ref))
    for q in NIVELES:
        enc = f"s{i}_cq{q}.mkv"
        run(["ffmpeg", "-y", "-v", "error", "-hwaccel", "cuda", "-i", ref, "-map", "0:v:0",
             "-c:v", "hevc_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", str(q), "-b:v", "0",
             "-maxrate", "40M", "-bufsize", "80M",
             "-profile:v", "main10", "-pix_fmt", "p010le", "-spatial-aq", "1", "-temporal-aq", "1",
             "-rc-lookahead", "32", "-bf", "4", "-b_ref_mode", "middle", "-fps_mode", "passthrough", enc])
        r = res[q]
        r["seg"] += trabajado
        n_enc = frames(enc)
        if n_enc != n_ref:
            print("OJO cuadros distintos", enc, n_ref, n_enc)
        r["frames"] += n_enc
        r["bytes"] += os.path.getsize(os.path.join(OUT, enc))
        log = f"vmaf{i}_{q}.json"
        run(["ffmpeg", "-v", "error", "-i", enc, "-i", ref, "-lavfi",
             "[0:v]settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p10le[d];"
             "[1:v]settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p10le[r];"
             f"[d][r]libvmaf=n_threads=12:log_fmt=json:log_path={log}", "-f", "null", "-"])
        v = json.load(open(os.path.join(OUT, log)))
        scores = sorted(f["metrics"]["vmaf"] for f in v["frames"])
        r["vmaf"].append(sum(scores) / len(scores))
        r["min"].append(scores[0])
        r["p1"].append(scores[len(scores) // 100])
        print("trozo", i, "cq", q, "vmaf", round(r["vmaf"][-1], 2), "peor 1%", round(r["p1"][-1], 2), flush=True)

eng = max((mbps(s) for s in audios if s.get("tags", {}).get("language") == "eng"), default=0)
spa = max((mbps(s) for s in audios if s.get("tags", {}).get("language") == "spa"), default=0)
audio_bytes = (eng + spa) * 1e6 / 8 * dur
tabla = []
for q, r in res.items():
    ratio = r["bytes"] / ref_bytes
    fps = r["frames"] / r["seg"]
    tabla.append({"cq": q, "video_pct": round(ratio * 100, 1),
                  "final_gb": round((video_bytes * ratio + audio_bytes) / 1024 ** 3, 1),
                  "vmaf": round(sum(r["vmaf"]) / 3, 2), "peor_trozo": round(min(r["vmaf"]), 2),
                  "p1": round(min(r["p1"]), 2), "min_pelicula": round(dur * 23.976 / fps / 60, 1), "fps": round(fps)})
despues = os.stat(SRC)
salida = {"original_gb": round(antes.st_size / 1024 ** 3, 1), "audio_conservado_gb": round(audio_bytes / 1024 ** 3, 1),
          "original_sin_cambios": (antes.st_size, antes.st_mtime) == (despues.st_size, despues.st_mtime),
          "niveles": tabla}
json.dump(salida, open(os.path.join(OUT, "resultado.json"), "w"), indent=1)
print(json.dumps(salida, indent=1))
