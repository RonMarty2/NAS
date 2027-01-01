# La Odisea (4K HDR10): se convierte leyendo directo del NAS, sin copiarla a la portatil (no entra). Decision de Ronald, 01-01-2027: CQ 24, todos los audios y subtitulos.
# NUNCA borra ni cambia la original: Ronald la ve antes en su tele. Uso: Python314 odisea.py [prueba]
# Sin «prueba»: espera a que Thunderbolts termine, detiene la tanda 2, convierte, controla, sube y vuelve a prender la tanda 2.
import ctypes, hashlib, json, os, subprocess as s, sys, threading, time
from pathlib import Path
PRUEBA = sys.argv[1:] == ["prueba"]; sys.argv = sys.argv[:1]
import tanda as t
K = "odisea"; D = t.B / K; D.mkdir(exist_ok=True); m = {"ruta": "peliculas/La Odisea (2026)/La Odisea (2026).mkv", "tam": 91835087811, "dur": 10355.72}
PY = sys.executable; NOTA = t.B / "tanda.txt"; BL = "select=lt(mod(n\\,24000)\\,24)"  # 24 cuadros seguidos cada 1000 s, para comparar

def dato(f, *x): return json.loads(t.sonda(f, "-of", "json", *x))
def hdr(f, desde=""):
    j = dato(f, "-select_streams", "v:0", "-show_frames", "-read_intervals", desde + "%+#1", "-show_entries", "frame=side_data_list,pix_fmt,width,height,color_space,color_transfer,color_primaries,color_range")["frames"][0]
    return {k: v for k, v in j.items() if k != "side_data_list"}, {x["side_data_type"]: x for x in j.get("side_data_list", []) if "H.26" not in x["side_data_type"]}
def pistas(f): return [(p["codec_name"], p.get("channels"), {a.lower(): b for a, b in p.get("tags", {}).items()}.get("language")) for p in t.pistas(f)["streams"] if p["codec_type"] in ("audio", "subtitle")]

def convertir():
    cab = D / "cabeza.mkv"
    with open(cab, "wb") as g: s.run(t.SSH + [f"head -c 300000000 {t.shlex.quote(t.V + m['ruta'])}"], stdin=s.DEVNULL, stdout=g)
    v = [x for x in t.video(24)]; v[v.index("-maxrate") + 1] = "100M"; v[v.index("-bufsize") + 1] = "200M"
    for a, b in (("-color_primaries", "bt2020"), ("-color_trc", "smpte2084"), ("-colorspace", "bt2020nc")): v[v.index(a) + 1] = b
    c = ["ffmpeg", "-hide_banner", "-v", "error", "-y", "-progress", "avance.txt", "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a", "-map", "0:s?", "-map_metadata", "0", "-map_chapters", "0", "-fps_mode", "passthrough", *v,
         "-c:a", "copy", "-c:s", "copy", "-max_muxing_queue_size", "9999", "liviana.mkv", "-map", "0:v:0", "-vf", BL, "-fps_mode", "passthrough", "-c:v", "ffv1", "-level", "3", "-slices", "16", "-an", "-sn", "ref.mkv"]
    tam = 2_500_000_000 if PRUEBA else m["tam"]; n = 0; h = hashlib.sha256(); t0 = u = time.time(); err = open(D / "errores_conv.txt", "w", encoding="utf-8")
    lee = s.Popen(t.SSH + [f"head -c {tam} {t.shlex.quote(t.V + m['ruta'])}"], stdin=s.DEVNULL, stdout=s.PIPE); f = s.Popen(c, cwd=D, stdin=s.PIPE, stdout=s.DEVNULL, stderr=err, creationflags=0x4000)
    threading.Thread(target=t.regulador_pc.regular, args=([f.pid],), kwargs={"terminado": lambda: f.poll() is not None}, daemon=True).start()
    try:
        while b := lee.stdout.read(4 << 20):
            f.stdin.write(b); h.update(b); n += len(b)
            if time.time() - u > 15: u = time.time(); t.mira(D); t.avance("video", f"odisea: convirtiendo {n/tam*100:.0f} % | leidos {n/1e9:.1f} GB | faltan {(tam-n)/(n/(u-t0))/60:.0f} min")
        f.stdin.close(); f.wait()
    except BaseException: lee.kill(); f.kill(); f.wait(); raise
    finally: err.close()
    e = (D / "errores_conv.txt").read_text(encoding="utf-8", errors="replace").strip()
    if f.returncode or n != tam: raise RuntimeError(f"no se completo: leidos {n} de {tam}, salida {f.returncode}: {e[-300:]}")
    cu = int([x for x in (D / "avance.txt").read_text().splitlines() if x.startswith("frame=")][-1][6:])
    if not PRUEBA:
        hn = t.nas(f"nice -n 19 sha256sum {t.shlex.quote(t.V + m['ruta'])}")[1].split()[0].lstrip("\\")
        if hn != h.hexdigest(): raise RuntimeError("lo leido no es igual a la original")
    t.est(K, huella=h.hexdigest(), cuadros=cu, convertida=time.strftime("%H:%M"), avisos_conv=len(e.splitlines()))
    t.di(f"odisea: convertida, {cu} cuadros, {(D/'liviana.mkv').stat().st_size/1e9:.2f} GB, avisos {len(e.splitlines())}, en {(time.time()-t0)/60:.0f} min")

def controlar():
    f = D / "liviana.mkv"; mal = []; e = t.est(K); dur = float(t.pistas(f)["format"]["duration"])
    cu, er = t.corre(["-hwaccel", "cuda", "-i", "liviana.mkv", "-map", "0:v:0", "-map", "0:a", "-fps_mode", "passthrough", "-f", "null", "-"], D, "video", dur, "controlando"); (D / "errores.txt").write_text("\n".join(er), encoding="utf-8")
    if pistas(f) != pistas(D / "cabeza.mkv"): mal.append(f"pistas distintas: {pistas(f)} y {pistas(D / 'cabeza.mkv')}")
    o = hdr(D / "cabeza.mkv")
    for p in ([0, 20] if PRUEBA else [0, 3000, 6000, 10000]):
        if hdr(f, str(p)) != o: mal.append(f"HDR distinto en {p} s: {hdr(f, str(p))}")
    if cu != e["cuadros"]: mal.append(f"{cu} cuadros y no {e['cuadros']}")
    if not PRUEBA and abs(dur - m["dur"]) > .6: mal.append(f"dura {dur:.2f} y no {m['dur']}")
    if not PRUEBA and abs(cu - m["dur"] * 24000 / 1001) > 24: mal.append(f"cuadros {cu}, no calzan con la duracion")
    if er: mal.append(f"{len(er)} errores al abrirla entera")
    g = "settb=1/24000,setpts=N*1001,format=yuv420p10le"
    t.corre(["-i", "liviana.mkv", "-i", "ref.mkv", "-lavfi", f"[0:v]{BL},{g}[a];[1:v]{g}[b];[a][b]libvmaf=model=version=vmaf_4k_v0.6.1:n_threads=10:log_fmt=json:log_path=v.json", "-an", "-sn", "-f", "null", "-"], D, que="parecido")
    v = [x["metrics"]["vmaf"] for x in json.loads((D / "v.json").read_text())["frames"]]; pr, p1 = t.resumen(v); peor = v.index(min(v)); tam = f.stat().st_size
    if pr < 90: mal.append(f"parecido {pr:.1f}")
    fi = f"select=eq(n\\,{peor})"; t.corre(["-i", "ref.mkv", "-i", "liviana.mkv", "-lavfi", f"[0:v]{fi}[a];[1:v]{BL},{fi}[b];[a][b]vstack", "-frames:v", "1", "-fps_mode", "passthrough", "peor.png"], D, que="foto")
    t.di(f"odisea: control: {tam/1e9:.2f} GB, dura {dur:.2f}, parecido {pr:.1f}, peor 1 % {p1:.1f} en {len(v)} cuadros (medidor no hecho para HDR), HDR revisado, fallas {mal}")
    if mal: raise t.Apartar("no paso el control: " + "; ".join(mal))
    t.est(K, controlada=t.huella(f, D)[0], vmaf=[round(pr, 2), round(p1, 2)], tam=tam, cuadros_final=cu, dur_final=dur)

if __name__ == "__main__":
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    if PRUEBA: K = "odisea_prueba"; D = t.B / K; D.mkdir(exist_ok=True); convertir(); controlar(); print("PRUEBA BIEN"); sys.exit()
    para = t.B / "PARAR"
    while "thunderbolts: FIN" not in NOTA.read_text(encoding="utf-8"): t.mira(D); time.sleep(20)
    t.di("odisea: Thunderbolts termino; detengo la tanda 2 un rato"); para.write_text("odisea"); sk = t.socket.socket()
    while True:
        try: sk.bind(("127.0.0.1", 47318)); break
        except OSError: time.sleep(3)
    para.unlink()
    try:
        for i in range(2):
            try:
                if not t.est(K).get("convertida"): convertir()
                if not t.est(K).get("controlada"): controlar()
                t.subir(K, m); break
            except t.Apartar as x: t.di(f"odisea: APARTADA: {x}"); break
            except t.Parar: raise
            except Exception as x: t.di(f"odisea: FALLA {i+1}: {type(x).__name__}: {x}"); time.sleep(30)
        t.di("odisea: FIN. La original NO se borra hasta que Ronald la vea en su tele")
    finally: sk.close()
    with open(t.B / "tanda2_salida.txt", "a", encoding="utf-8") as g: s.run([PY, "-B", "-X", "utf8", str(Path(t.__file__)), "2"], cwd=t.B, stdout=g, stderr=s.STDOUT)
