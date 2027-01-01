# Convierte los trozos con cada receta, estima el peso de la película entera y mide el parecido. Uso: medir.py receta[@trozos] ...   ej.: nv27 uhq30 x265medium20@09,14,17
import json, os, re, subprocess as s, sys, threading, time
from pathlib import Path
os.chdir(Path(__file__).parent); sys.path.insert(0, "C:/Users/lmigu/SynologyDrive/_AGENTES_CENTRAL/herramientas"); import regulador_pc
DUR = 7930.56; T = sorted(Path("tr").glob("??.mkv"))
def corre(c):
    p = s.Popen(c, stdout=s.DEVNULL, stderr=s.PIPE, text=True, errors="replace", creationflags=0x4000)
    threading.Thread(target=regulador_pc.regular, args=([p.pid],), kwargs={"terminado": lambda: p.poll() is not None}, daemon=True).start()
    e = p.communicate()[1]
    if p.returncode: raise SystemExit("FALLA " + e[-500:])
def video(r):
    m = re.match(r"(nv|uhq_solo|uhq_p5|uhq_p6q|uhq|x265medium|x265slow)(\d+)$", r); k, q = m[1], m[2]
    if k.startswith("x265"): return ["-c:v", "libx265", "-preset", k[4:], "-crf", q, "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error:aq-mode=3"]
    return ["-c:v", "hevc_nvenc", "-preset", "p5" if k == "uhq_p5" else "p6" if k == "uhq_p6q" else "p7", "-tune", "uhq" if k[:3] == "uhq" else "hq", "-profile:v", "main10", "-pix_fmt", "p010le", "-rc", "vbr", "-cq", q, "-b:v", "0", "-maxrate", "60M", "-bufsize", "120M",
            "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32", "-bf", "4", "-b_ref_mode", "middle", "-multipass", "disabled" if k == "uhq_solo" else "qres" if k == "uhq_p6q" else "fullres"]
def dato(f, que): return float(s.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", f"stream={que}", "-of", "csv=p=0", f], capture_output=True, text=True).stdout.strip().strip(",") or 0)
cu = {t.stem: dato(str(t), "nb_read_packets") for t in T}
for a in sys.argv[1:]:
    r, _, sel = a.partition("@"); el = [t for t in T if not sel or t.stem in sel.split(",")]; d = Path("m_" + r); d.mkdir(exist_ok=True); bytes_, cuadros, tc, todo, por = 0, 0, 0, [], {}
    for t in el:
        f = d / t.name; t0 = time.time(); corre(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(t), "-map", "0:v:0", "-an", "-fps_mode", "passthrough", *video(r), str(f)]); tc += time.time() - t0
        g = "setpts=N*1001/24000/TB,format=yuv420p10le"; lg = f"{d.name}_{t.stem}.json"
        corre(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-i", str(f), "-i", str(t), "-lavfi", f"[0:v]{g}[a];[1:v]{g}[b];[a][b]libvmaf=n_threads=12:n_subsample=4:log_fmt=json:log_path={lg}", "-map_metadata", "-1", "-an", "-sn", "-f", "null", "-"])
        v = [x["metrics"]["vmaf"] for x in json.loads(Path(lg).read_text())["frames"]]; os.replace(lg, d / (t.stem + ".json")); todo += v; v.sort(); por[t.stem] = (sum(v) / len(v), v[len(v) // 100])
        bytes_ += f.stat().st_size; cuadros += cu[t.stem]
        Path("medir.txt").write_text(f"{time.strftime('%H:%M:%S')} {r}: {len(por)} de {len(el)} trozos\n")
    seg = cuadros * 1001 / 24000; mb = bytes_ * 8 / seg / 1e6; todo.sort(); peor = sorted(por.items(), key=lambda x: x[1][1])[:4]
    print(f"{time.strftime('%H:%M:%S')} {r}{'@' + sel if sel else ''}: video {mb:.2f} Mbps = {mb*1e6/8*DUR/2**30:.2f} GB | parecido {sum(todo)/len(todo):.2f}, peor 1 % {todo[len(todo)//100]:.2f} | {seg/tc:.2f}x, entera {DUR/(seg/tc)/3600:.1f} h | peores " + " ".join(f"{k}:{p:.1f}/{q:.1f}" for k, (p, q) in peor), flush=True)
