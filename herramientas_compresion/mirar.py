# Pone lado a lado original y versiones, en el peor cuadro de cada escena, a tamaño real (recorte de 640x400)
import json, subprocess as s, sys
from pathlib import Path
A = Path(__file__).parent; ver = sys.argv[1].split(","); esc = sys.argv[2].split(",")
for t in esc:
    fr = json.loads((A / f"m_{ver[0]}/{t}.json").read_text())["frames"]; n = min(fr, key=lambda x: x["metrics"]["vmaf"])["frameNum"]
    fs = [A / f"tr/{t}.mkv"] + [A / f"m_{v}/{t}.mkv" for v in ver]
    c = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    for f in fs: c += ["-i", str(f)]
    g = "".join(f"[{i}:v]select=eq(n\\,{n}),crop=640:400,eq=gamma=1.3[v{i}];" for i in range(len(fs))) + "".join(f"[v{i}]" for i in range(len(fs))) + f"hstack={len(fs)}"
    s.run(c + ["-lavfi", g, "-frames:v", "1", "-fps_mode", "passthrough", str(A / f"ver_{t}.png")]); print(t, "cuadro", n, [round(json.loads((A / f'm_{v}/{t}.json').read_text())['frames'][n // 4]['metrics']['vmaf'], 1) for v in ver])
