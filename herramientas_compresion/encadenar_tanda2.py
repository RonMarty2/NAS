# Arranca «tanda.py 2» cuando termina la que esta corriendo, para las peliculas sumadas a tanda2.json (02-01-2027).
# Corre como la tarea de Windows «PeliculasTanda2» (al entrar y cada 10 min); se borra sola cuando no queda ninguna.
import json, os, socket, subprocess as s, sys
from pathlib import Path

B = Path(os.environ["LOCALAPPDATA"]) / "Temp/pelis8"
T = Path(__file__).with_name("tanda.py")


def pendientes():
    for x in json.loads((B / "tanda2.json").read_text(encoding="utf-8")):
        p = B / x["clave"] / "estado.json"
        e = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        if not (e.get("subida") or e.get("apartada") or e.get("espera")):
            yield x["clave"]


if (B / "PARAR").exists():
    sys.exit()
try:
    u = socket.socket()
    u.bind(("127.0.0.1", 47318))  # el mismo candado de tanda.py: si esta corriendo, no se toca
    u.close()
except OSError:
    sys.exit()
if not list(pendientes()):
    s.run(["schtasks", "/Delete", "/TN", "PeliculasTanda2", "/F"], creationflags=0x08000000)
    sys.exit()
s.run([sys.executable.replace("pythonw.exe", "python.exe"), "-B", "-X", "utf8", str(T), "2"], creationflags=0x08000000)
