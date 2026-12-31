# Sigue la copia por SSH (solo lee en el NAS) desde copiar.json. Avance en copiar.txt; cancelar: crear PARAR en esta carpeta
import json, subprocess, sys, time
from pathlib import Path
A = Path(__file__).parent; N = "Duro de matar (1988) 1080p DTSHD-MA.mkv"
O = "/volume1/video/peliculas/Duro de matar (1988)/" + N; D = A / N; E = A / "copiar.json"; C = 32 << 20
SSH = ["ssh", "-i", str(Path.home() / ".ssh/id_ed25519_nas"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10", "-o", "StrictHostKeyChecking=yes", "-o", "HostKeyAlias=100.112.204.87", "RND261190@192.168.100.216"]
tam = D.stat().st_size; n = -(-tam // C); ya = set(json.loads(E.read_text())); t0 = time.time(); hechos = 0; fallos = 0
while len(ya) < n and fallos < 6 and not (A / "PARAR").exists():
    i = next(x for x in range(n) if x not in ya); j = i
    while j < n and j not in ya: j += 1
    p = subprocess.Popen(SSH + ["dd if='%s' bs=32M skip=%d count=%d 2>/dev/null" % (O, i, j - i)], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    with open(D, "r+b") as g:
        while i < j and not (A / "PARAR").exists():
            r = min(C, tam - i * C); g.seek(i * C)
            while r:
                x = p.stdout.read(min(1 << 20, r))
                if not x: break
                g.write(x); r -= len(x)
            if r: break
            g.flush(); ya.add(i); i += 1; hechos += 1; E.write_text(json.dumps(sorted(ya)))
            s = hechos * C / (time.time() - t0)
            (A / "copiar.txt").write_text("%.1f de %.1f GB | %.0f MB/s | faltan %.0f min\n" % (len(ya) * C / 1e9, tam / 1e9, s / 1e6, (n - len(ya)) * C / s / 60), encoding="utf-8")
    p.kill(); p.wait()
    if i < j: fallos += 1; time.sleep(5)
print("COMPLETA" if len(ya) == n else "INCOMPLETA", len(ya), "de", n, "trozos;", round((time.time() - t0) / 60, 1), "min; cortes", fallos)
