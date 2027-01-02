import json, os, shutil, sys, time
from pathlib import Path
T = Path("C:/SynologyDrive/SynologyDrive/NAS/herramientas_compresion"); k = sys.argv[1]
W = Path(os.environ["LOCALAPPDATA"])/f"Temp/pelis8_trozos/{k}_w"; W.mkdir(parents=True, exist_ok=True)
L = json.loads((T/"tanda2.json").read_text(encoding="utf-8"))
for n in ("lista.json", "tanda2.json"): (W/n).write_text(json.dumps(L), encoding="utf-8")
x = (T/"tanda_subida_aparte_0201.py").read_text(encoding="utf-8").replace('/ "Temp/pelis8"', f'/ "Temp/pelis8_trozos/{k}_w"'); (W/"tanda_t.py").write_text(x, encoding="utf-8")
sys.path.insert(0, str(W)); sys.argv = ["x", "2"]; import tanda_t as t
(t.B/k).mkdir(exist_ok=True); t0 = time.time(); ok = t.intenta(k, t.peso_antes, t.M[k] and dict((a, c) for a, _, c in t.PELIS)[k])
v = json.loads((Path(os.environ["LOCALAPPDATA"])/f"Temp/pelis8/{k}/estado.json").read_text(encoding="utf-8"))
print("RESULTADO", k, "PASA" if ok else "APARTADA", t.est(k), "| entera:", v.get("corta") or v.get("apartada"), "|", round(time.time()-t0), "s")
