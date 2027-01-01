# Trae 24 trozos de 40 s de la original (el NAS solo lee) y arma una hoja con una fila de fotos por trozo
import os, subprocess as s, time
from pathlib import Path
os.chdir(Path(__file__).parent); Path("tr").mkdir(exist_ok=True)
O = "/volume1/video/peliculas/Duro de matar (1988)/Duro de matar (1988) 1080p DTSHD-MA.mkv"
SSH = ["ssh", "-i", str(Path.home() / ".ssh/id_ed25519_nas"), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "HostKeyAlias=100.112.204.87", "RND261190@192.168.100.216"]
j = s.run(SSH + [f"ffprobe -v error -show_entries stream=index,codec_name:stream_tags=language,BPS,BPS-eng,NUMBER_OF_BYTES,NUMBER_OF_BYTES-eng -of compact '{O}'"], capture_output=True, text=True, stdin=s.DEVNULL).stdout
Path("pistas.txt").write_text(j); print("\n".join(l for l in j.splitlines() if any(f"index={k}|" in l for k in (0, 1, 2, 3)))); print("subtitulos bytes", sum(int(l.split("NUMBER_OF_BYTES")[1].split("=")[1].split("|")[0]) for l in j.splitlines() if "pgs" in l and "NUMBER_OF_BYTES" in l))
t0 = time.time()
for i in range(24):
    ini = 150 + i * 320; f = f"tr/{i:02d}.mkv"
    if not Path(f).exists() or os.path.getsize(f) < 1e6:
        with open(f + ".p", "wb") as g: s.run(SSH + [f"nice -n 10 ffmpeg -v error -nostdin -ss {ini} -i '{O}' -t 40 -map 0:0 -map 0:2 -map 0:3 -c copy -f matroska -"], stdout=g, stdin=s.DEVNULL, stderr=s.DEVNULL)
        os.replace(f + ".p", f)
    s.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", f, "-vf", "fps=1/7,scale=230:-1,tile=6x1", "-frames:v", "1", f"tr/{i:02d}.png"], creationflags=0x4000)
    Path("traer.txt").write_text(f"{i+1} de 24 | {sum(x.stat().st_size for x in Path('tr').glob('*.mkv'))/1e9:.1f} GB | {time.time()-t0:.0f} s")
s.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", "tr/%02d.png", "-vf", "tile=1x24", "-frames:v", "1", "hoja.png"]); print(Path("traer.txt").read_text())
