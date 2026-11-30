"""Cuentas de capítulos: qué se tiene, qué falta y qué aún no sale.

Una sola regla para Catálogo, Faltantes, el detalle de serie y la bandeja.
Sin red ni base de datos.
"""
import os
import time


def today():
    return time.strftime("%Y-%m-%d")


def breakdown(detail, owned, now=None):
    """Compara lo que tienes con la lista oficial de una serie.

    `detail` es la ficha de TMDB; `owned` es {temporada: {capítulos}}.
    Los faltantes se cuentan por NÚMERO: un archivo numerado fuera de la lista
    oficial nunca tapa un hueco, se informa aparte en `extras`.
    """
    now = now or today()
    last = detail.get("last_aired") or None  # [temporada, capítulo] ya emitido
    seasons = []
    listed = set()
    extras = []
    for s in detail.get("seasons") or []:
        num = s["season_number"]
        listed.add(num)
        total = s.get("episode_count") or 0
        have = set(owned.get(num, set()))
        official = set(range(1, total + 1))
        aired = set(official)
        if (s.get("air_date") or "") > now:
            aired = set()
        elif last and num > last[0]:
            aired = set()
        elif last and num == last[0]:
            aired = {e for e in official if e <= last[1]}
        unaired = official - aired - have
        missing = sorted(aired - have)
        extras.extend((num, e) for e in sorted(have - official))
        seasons.append({
            "season_number": num,
            "name": s.get("name") or f"Temporada {num}",
            "total_count": total,
            "owned_count": len(have & official),
            "missing_episodes": missing,
            "missing_count": len(missing),
            "unaired": sorted(unaired),
            "complete": total > 0 and not missing and not unaired,
        })
    # Temporadas que tienes y la lista oficial no trae (los especiales no cuentan).
    for num in sorted(set(owned) - listed - {0}):
        extras.extend((num, e) for e in sorted(owned[num]))
    owned_total = sum(s["owned_count"] for s in seasons)
    missing_total = sum(s["missing_count"] for s in seasons)
    unaired_total = sum(len(s["unaired"]) for s in seasons)
    expected_total = sum(s["total_count"] for s in seasons) - unaired_total
    if not expected_total and not unaired_total:
        status = "sin_revisar"  # ficha sin capítulos: no se puede afirmar nada
    elif missing_total:
        status = "faltan"
    else:
        status = "completa"
    return {
        "status": status,
        "seasons": seasons,
        "owned_total": owned_total,
        "expected_total": expected_total,
        "missing_total": missing_total,
        "unaired_total": unaired_total,
        "extras": extras,
    }


def ranges(numbers):
    """[1, 2, 3, 7] -> '1-3, 7'."""
    out = []
    nums = sorted(set(numbers))
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        if j - i >= 2:
            out.append(f"{nums[i]}-{nums[j]}")
        else:
            out.extend(str(n) for n in nums[i:j + 1])
        i = j + 1
    return ", ".join(out)


def gone_checker(roots):
    """Devuelve gone(ruta): True si el archivo ya no existe en una biblioteca
    que sí está disponible. Si la carpeta no se puede leer o el volumen no está
    montado, no concluye nada (así un fallo del disco no marca todo como falta).
    """
    listings = {}
    mounted = {}

    def _listing(folder):
        if folder not in listings:
            try:
                listings[folder] = set(os.listdir(folder))
            except (FileNotFoundError, NotADirectoryError):
                listings[folder] = set()
            except OSError:
                listings[folder] = None
        return listings[folder]

    def _mounted(root):
        if root not in mounted:
            mounted[root] = bool(_listing(root))
        return mounted[root]

    def gone(path):
        if not path:
            return False
        folder, name = os.path.split(path)
        names = _listing(folder)
        if names is None or name in names:
            return False
        for root in roots:
            base = (root or "").rstrip("/\\")
            if base and path.startswith((base + "/", base + os.sep)) and _mounted(base):
                return True
        return False

    return gone
