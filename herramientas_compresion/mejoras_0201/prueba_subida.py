import json, os, re, subprocess as s, sys, time, shutil
from pathlib import Path
T = Path("C:/SynologyDrive/SynologyDrive/NAS/herramientas_compresion"); W = Path(os.environ["LOCALAPPDATA"])/"Temp/pelis8_prueba"; W.mkdir(exist_ok=True)
N = "/tmp/prueba_tanda_0201/"; P = sys.executable
x = (T/"tanda_subida_aparte_0201.py").read_text(encoding="utf-8")
for a, b in (('/ "Temp/pelis8"', '/ "Temp/pelis8_prueba"'), ('V = "/volume1/video/"', f'V = "{N}"'), ('Path("C:/SynologyDrive/SynologyDrive/NAS/PLAN_COMPRESION.md")', 'B / "PLAN.md"'), ("47318", "47399"), ("- 4e9", "- 0"), ("- tam < 75e9", '- tam < float(os.environ.get("PISO", "75e9"))')):
    assert x.count(a) >= 1, a; x = x.replace(a, b)
i = x.index("def subir("); v = "b := g.read(4 << 20)"; assert x[i:].count(v) == 1  # lento solo al subir
x = x[:i] + x[i:].replace(v, "b := (time.sleep(.5), g.read(max(1, tam // 60)))[1]")
(W/"tanda.py").write_text(x, encoding="utf-8"); (W/"PLAN.md").write_text("# prueba\n", encoding="utf-8")
SSH = re.search(r'^SSH = (\[.*\])$', x, re.M)[1]; SSH = eval(SSH, {"str": str, "Path": Path})
def nas(c, e=None): r = s.run(SSH+[c], input=e, stdin=None if e else s.DEVNULL, capture_output=True); return r.stdout.decode("utf-8", "replace").strip()
L = []
nas(f"mkdir -p {N}")
for i, k in enumerate(("uno", "dos", "tres")):
    nom = f"Prueba {k} (200{i})"; f = W/f"o_{k}.mkv"
    s.run(["ffmpeg","-v","error","-y","-f","lavfi","-i",f"testsrc2=size=1280x720:rate=24000/1001:duration=60,hue=h={i*60}","-f","lavfi","-i","sine=duration=60","-c:v","libx264","-preset","ultrafast","-b:v","12M","-minrate","12M","-maxrate","12M","-bufsize","12M","-x264-params","nal-hrd=cbr","-c:a","ac3","-metadata:s:a:0","language=spa",str(f)], check=True)
    r = f"peliculas/{nom}/{nom}.mkv"; nas(f"mkdir -p '{N}peliculas/{nom}' && cat > '{N}{r}'", f.read_bytes())
    d = float(s.run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",str(f)],capture_output=True,text=True).stdout)
    L.append(dict(clave=k, ruta=r, tam=f.stat().st_size, dur=d, fps=24000/1001, audios=["1"])); (W/k).mkdir(exist_ok=True); (W/k/"estado.json").write_text('{"cq": 24}')
for n in ("lista.json", "tanda2.json"): (W/n).write_text(json.dumps(L), encoding="utf-8")
sumas = lambda: nas(f"cd {N}peliculas && sha256sum */Prueba*\\).mkv"); antes = sumas()
def lanza(**e): (W/"avance_subida.txt").unlink(missing_ok=True); return s.Popen([P,"-B","-X","utf8",str(W/"tanda.py"),"2"], env={**os.environ, **e}, stdout=open(W/"salida.txt","a"), stderr=s.STDOUT)
def espera(c, p, m=400):
    t = time.time()
    while time.time()-t < m and p.poll() is None:
        if c(): return True
        time.sleep(.3)
    return c()
av = lambda: (W/"avance_subida.txt").read_text(encoding="utf-8") if (W/"avance_subida.txt").exists() else ""
ls = lambda: nas(f"cd {N}peliculas && ls */*LIVIANA* 2>/dev/null").splitlines(); est = lambda k: json.loads((W/k/"estado.json").read_text(encoding="utf-8")); log = lambda: (W/"tanda.txt").read_text(encoding="utf-8")
R = []
def ok(n, b, x=""): R.append(b); print("BIEN " if b else "MAL  ", n, x, flush=True)
p = lanza(); a = espera(lambda: "uno: subiendo" in av(), p); s.run(["taskkill","/F","/T","/PID",str(p.pid)], capture_output=True); time.sleep(2); l = ls()
ok("1 corte brusco a media subida: sin .mkv final", a and not any(z.endswith(".mkv") for z in l), l)
p = lanza(); a = espera(lambda: "uno: subiendo" in av(), p); (W/"PARAR").write_text("x"); p.wait(200); l = ls()
ok("2 parada a media subida: nada a medias en el NAS", a and l == [] and "PARADA a pedido" in log(), l)
(W/"PARAR").unlink(); n = len(log()); p = lanza(); p.wait(900); t = log()[n:]; l = ls()
h = nas(f"cd {N}peliculas && sha256sum */*LIVIANA.mkv"); ok("3 relanzada: las tres arriba, huella igual, nada a medias", len([z for z in l if z.endswith(".mkv")]) == 3 and not any("subiendo" in z for z in l) and all(est(k).get("subida") and est(k)["controlada"] in h for k in ("uno","dos","tres")) and "TANDA TERMINADA" in t, l)
# a la vez: otra pelicula termina su control mientras la anterior aun sube
ix = lambda q: t.find(q); ok("4 otra se convierte mientras una sube", 0 <= ix("dos: control") < ix("uno: EN EL NAS") or 0 <= ix("tres: control") < ix("dos: EN EL NAS")); print(t)
ok("5 originales del NAS intactas", sumas() == antes)
def sin(k): e = est(k); e.pop("subida"); (W/k/"estado.json").write_text(json.dumps(e))
sin("uno"); p = lanza(); p.wait(200); ok("6 corte tras ponerle nombre: la reconoce y no la sube otra vez", bool(est("uno").get("subida")) and "subiendo" not in av() and not est("uno").get("apartada"))
sin("dos"); nas(f"rm '{N}peliculas/Prueba dos (2001)/Prueba dos (2001) - LIVIANA.mkv'"); p = lanza(PISO="9e15"); p.wait(200); ok("7 sin espacio en el NAS no sube", not est("dos").get("subida") and "75 GB" in est("dos").get("espera","") and not any("dos" in z and not z.endswith(".nfo") for z in ls()))
nas(f"rm -r {N}"); print(sum(R), "de", len(R))
