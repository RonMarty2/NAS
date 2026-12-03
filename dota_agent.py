"""Avisa al NAS si Dota 2 está abierto. Es lo que hace que la app pause las
descargas mientras juegas (regla de Ronald: «no debe lentear para nada mi juego»).

La app corre en el NAS y no puede ver los procesos del PC, así que este agente,
que vive en el PC, le dice cada 20 s si `dota2.exe` está corriendo. Si el agente
no está o el PC está apagado, la app no se bloquea: descarga normal.

Uso:
    python dota_agent.py            # una vez (para probar)
    python dota_agent.py --loop     # cada 20 s (lo que programa la tarea)
    Python de Windows: pythonw dota_agent.py --loop   (sin ventana)

Variables (opcionales): NAS_URL, NAS_USER, NAS_PASS
    NAS_URL por defecto http://100.112.204.87:8678 (Tailscale del NAS)
"""
import base64
import os
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

NAS = os.environ.get("NAS_URL", "http://100.112.204.87:8678").rstrip("/")
USER = os.environ.get("NAS_USER", "")
CLAVE = os.environ.get("NAS_PASS", "")
CADA = 20
SIN_VENTANA = 0x08000000          # CREATE_NO_WINDOW (Windows)


def dota_abierto():
    """¿Está corriendo dota2.exe? (tasklist: no pide permisos de admin)."""
    try:
        # bytes, no texto: tasklist habla en la página de códigos de Windows
        # (cp1252/cp850) y con text=True revienta al decodificar como UTF-8.
        salida = subprocess.run(["tasklist", "/FI", "IMAGENAME eq dota2.exe", "/NH"],
                                capture_output=True, timeout=15,
                                creationflags=SIN_VENTANA).stdout or b""
    except (OSError, subprocess.SubprocessError):
        return False
    salida = salida.decode("utf-8", "replace") if isinstance(salida, bytes) else str(salida)
    return "dota2.exe" in salida.lower()


def avisar(playing):
    """Le dice al NAS. Devuelve el estado que contestó (o {} si no pudo)."""
    datos = urllib.parse.urlencode({"playing": 1 if playing else 0,
                                    "device": socket.gethostname() or "pc"}).encode()
    peticion = urllib.request.Request(NAS + "/dota", data=datos)
    if CLAVE:
        usuario = (USER + ":" + CLAVE).encode()
        peticion.add_header("Authorization", "Basic " + base64.b64encode(usuario).decode())
    try:
        with urllib.request.urlopen(peticion, timeout=10) as respuesta:
            return respuesta.read().decode("utf-8", "replace")[:300]
    except Exception as exc:  # noqa: BLE001 - si el NAS no está, se reintenta luego
        return "sin respuesta del NAS: " + str(exc)[:120]


def main():
    una_vez = "--loop" not in sys.argv
    while True:
        estado = "abierto" if dota_abierto() else "cerrado"
        respuesta = avisar(estado == "abierto")
        if una_vez or "-v" in sys.argv:
            print("dota2.exe " + estado + " -> " + str(respuesta))
        if una_vez:
            return 0
        time.sleep(CADA)


if __name__ == "__main__":
    sys.exit(main())
