"""Dota 2 primero (pedido de Ronald, 29-11-2026).

La app corre en el NAS y el juego en el PC, así que no puede ver los procesos.
El PC avisa cada 20-30 s a `/dota` si `dota2.exe` está abierto; aquí se guarda
cuándo se oyó por última vez. Mientras haya partida (aviso de hace menos de 90 s):

- se pausan los torrents que mandó la app (categoría `nas-organizer`), para no
  subir el ping de la partida con la descarga por red;
- las descargas directas esperan (`wait_if_playing`);
- al cerrarse el juego, 60 s después, todo sigue donde estaba.

Si el PC no avisa (agente apagado o nunca instalado) no se bloquea nada: la app
no se queda muda ni deja de descargar.
"""
import threading
import time

from . import config

VENTANA = 90        # segundos de validez del aviso del PC
ESPERA_AL_VOLVER = 60   # 60 s cerrado antes de reanudar (por si cambia de partida)
_SLEEP = 15

_state = {"visto": 0.0, "jugando": False, "pausados": [], "ultimo_cambio": 0.0}
# Cada máquina avisa por su nombre (PC de escritorio, portátil…). Si CUALQUIERA
# está jugando, la app pausa: hoy solo hay un agente, pero si Ronald juega en el
# portátil tiene que valer también (no que se pisen los avisos).
_maquinas = {}      # nombre -> {"jugando": bool, "visto": float}
_maquina_lock = threading.Lock()
_lock = threading.Lock()
_hilo = None


def enabled():
    """Ajuste `descarga_dota` (por defecto encendido)."""
    raw = str(config.get("descarga_dota") or "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def report(playing, device=""):
    """Una máquina avisa si `dota2.exe` está abierto. Devuelve el estado guardado."""
    nombre = (device or "pc").strip()[:40] or "pc"
    ahora = time.time()
    with _maquina_lock:
        _maquinas[nombre] = {"jugando": bool(playing), "visto": ahora}
    with _lock:
        _state["visto"] = ahora
        if bool(playing) != _state["jugando"]:
            _state["ultimo_cambio"] = ahora
        _state["jugando"] = bool(playing)
        return dict(_state)


def playing():
    """¿Hay partida en alguna máquina? (aviso de hace menos de VENTANA)."""
    if not enabled():
        return False
    ahora = time.time()
    with _maquina_lock:
        maquinas = dict(_maquinas)
    if maquinas:
        return any(m["jugando"] and (ahora - m["visto"]) < VENTANA for m in maquinas.values())
    with _lock:
        visto, jugando = _state["visto"], _state["jugando"]
    return bool(jugando) and (ahora - visto) < VENTANA



def heavy_ok():
    """¿Se puede hacer trabajo pesado (descargar) ahora?"""
    return not playing()


def state():
    """Lo que se muestra en la pantalla de Descargas."""
    with _lock:
        data = dict(_state)
    with _maquina_lock:
        maquinas = dict(_maquinas)
    data["activo"] = playing()
    data["habilitado"] = enabled()
    data["hace"] = int(time.time() - data["visto"]) if data["visto"] else None
    data["pausados"] = len(data["pausados"])
    data["maquinas"] = [{"nombre": k, "jugando": v["jugando"],
                          "hace": int(time.time() - v["visto"])}
                         for k, v in sorted(maquinas.items())]
    return data


def wait_if_playing(step=5):
    """Espera (sin gastar) mientras haya partida. Devuelve los segundos esperados."""
    waited = 0
    while playing():
        time.sleep(step)
        waited += step
    return waited


def _qb_pause(hashes):
    from . import downloads
    if not hashes:
        return ""
    result = downloads.qb_action("|".join(hashes), "pausar")
    return result.get("mensaje") or ""


def _qb_resume(hashes):
    from . import downloads
    if not hashes:
        return ""
    result = downloads.qb_action("|".join(hashes), "reanudar")
    return result.get("mensaje") or ""


def _loop():
    cerrado_desde = None
    while True:
        try:
            if playing():
                cerrado_desde = None
                if not _state["pausados"]:
                    from . import downloads
                    data = downloads.qb_list()
                    a_pausar = [t["hash"] for t in data.get("items", [])
                                if t.get("hash") and t.get("progress", 0) < 100]
                    if a_pausar:
                        _qb_pause(a_pausar)
                        with _lock:
                            _state["pausados"] = a_pausar
            elif _state["pausados"]:
                # 60 s de juego cerrado antes de seguir: no reanudar entre partida
                # y partida.
                if cerrado_desde is None:
                    cerrado_desde = time.time()
                elif time.time() - cerrado_desde >= ESPERA_AL_VOLVER:
                    with _lock:
                        pausados = list(_state["pausados"])
                        _state["pausados"] = []
                    _qb_resume(pausados)
                    cerrado_desde = None
        except Exception:  # noqa: BLE001 - el vigía nunca debe morir
            pass
        time.sleep(_SLEEP)


def start_background():
    """Lanza el vigía (una sola vez)."""
    global _hilo
    with _lock:
        if _hilo and _hilo.is_alive():
            return _hilo
        _hilo = threading.Thread(target=_loop, name="nas-dota", daemon=True)
        _hilo.start()
        return _hilo
