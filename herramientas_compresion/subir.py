# Sube primera.mkv con nombre provisional, compara huella y espera el control para poner el nombre final. No toca la original.
import hashlib, os, re, subprocess as s, sys, threading, time
from pathlib import Path
os.chdir(Path(__file__).parent)
D = "/volume1/video/peliculas/Duro de matar (1988)"; F = "Duro de matar (1988) 1080p HEVC CQ19 DTSHD-MA.mkv"; L = "primera.mkv"; PRO = F[:-4] + ".subiendo"
SSH = ["ssh", "-i", str(Path.home() / ".ssh/id_ed25519_nas"), "-o", "BatchMode=yes", "-o", "ServerAliveInterval=15", "-o", "StrictHostKeyChecking=yes", "-o", "HostKeyAlias=100.112.204.87", "RND261190@192.168.100.216"]
def di(t): print(time.strftime("%H:%M:%S"), t, flush=True); Path("subir.txt").write_text(time.strftime("%H:%M:%S ") + t + "\n", encoding="utf-8")
def nas(c): r = s.run(SSH + [c], capture_output=True, text=True, stdin=s.DEVNULL); return r.returncode, r.stdout.strip(), r.stderr[-200:]
tam = os.path.getsize(L); libre = int(nas("df -B1 --output=avail /volume1 | tail -1")[1])
if libre - tam < 75e9: di(f"NO SUBO: quedarían {(libre-tam)/1e9:.1f} GB"); sys.exit(1)
if nas(f"test -e '{D}/{F}' || test -e '{D}/{PRO}'")[0] == 0: di("NO SUBO: ya existe ese nombre"); sys.exit(1)
con = {}
def control():
    p = s.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-stats", "-hwaccel", "cuda", "-i", L, "-map", "0:v", "-map", "0:a", "-fps_mode", "passthrough", "-f", "null", "-"], stderr=s.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=0x4000)
    ls = [x.strip() for x in re.split(r"[\r\n]+", p.stderr) if x.strip()]
    con["cuadros"] = max([int(m[1]) for x in ls if (m := re.search(r"frame=\s*(\d+)", x))] or [0]); con["err"] = [x for x in ls if "frame=" not in x and not x.startswith("size=")]
h = threading.Thread(target=control); h.start()
p = s.Popen(SSH + [f"cat > '{D}/{PRO}'"], stdin=s.PIPE); H = hashlib.sha256(); n = 0; t0 = time.time(); u = 0
with open(L, "rb") as f:
    while b := f.read(4 << 20):
        if Path("PARAR").exists(): p.kill(); di("CANCELADO"); sys.exit(3)
        p.stdin.write(b); H.update(b); n += len(b)
        if time.time() - u > 10: u = time.time(); v = n / (u - t0 + .01); di(f"subiendo {n/1e9:.1f} de {tam/1e9:.1f} GB | {v/1e6:.0f} MB/s | faltan {(tam-n)/v/60:.0f} min")
p.stdin.close()
if p.wait(): di("FALLA al subir"); sys.exit(1)
di("comparando huella en el NAS"); alla = nas(f"nice -n 19 sha256sum '{D}/{PRO}'")[1].split()[0]; h.join()
print("CONTROL cuadros", con["cuadros"], "errores", con["err"], flush=True)
if alla != H.hexdigest(): di("FALLA: huella distinta; queda con nombre provisional"); sys.exit(1)
if con["cuadros"] != 190092 or any("dca" not in e for e in con["err"]): di("HUELLA IGUAL, pero revisar los errores antes del nombre final"); sys.exit(2)
r = nas(f"mv -n '{D}/{PRO}' '{D}/{F}' && ls -la '{D}'/*.mkv && df -B1 --output=avail /volume1 | tail -1"); print(r[1], r[2]); di("SUBIDA y huella igual " + alla[:16])
