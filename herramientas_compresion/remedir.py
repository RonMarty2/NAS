"""Vuelve a medir el trozo 3 emparejando por numero de cuadro (no por marca de tiempo)."""
import json

base = open(r"F:\compresion_temp\piloto.py", encoding="utf-8").read().split("def probe(")[0]
exec(base)  # trae run() con la pausa por Dota

for q in NIVELES:
    log = f"vmaf3_{q}_cuadro.json"
    run(["ffmpeg", "-v", "error", "-i", f"s3_cq{q}.mkv", "-i", "ref3.mkv", "-lavfi",
         "[0:v]settb=AVTB,setpts=N*1001/24000/TB,format=yuv420p10le[d];"
         "[1:v]settb=AVTB,setpts=N*1001/24000/TB,format=yuv420p10le[r];"
         f"[d][r]libvmaf=n_threads=12:log_fmt=json:log_path={log}", "-f", "null", "-"])
    s = sorted(f["metrics"]["vmaf"] for f in json.load(open(f"{OUT}\\{log}"))["frames"])
    print("trozo 3 cq", q, "cuadros", len(s), "vmaf", round(sum(s) / len(s), 2),
          "peor 1%", round(s[len(s) // 100], 2), "bajo 60:", sum(x < 60 for x in s), flush=True)
