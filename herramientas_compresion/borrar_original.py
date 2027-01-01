# Borra del NAS UNA original ya convertida (regla de Ronald, 01-01-2027, en PLAN_COMPRESION.md). Lo corre PADRE.
# Uso: python borrar_original.py "<carpeta>" "<archivo original>" <bytes original> <bytes liviana> --si
import os
import subprocess
import sys
import time

R = r'\\RONNAS\video\peliculas'
carpeta, original, bo, bl = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
a = os.path.join(R, carpeta, original)
b = os.path.join(R, carpeta, carpeta + ' - LIVIANA.mkv')


def dur(p):
    return float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', p],
                                capture_output=True, text=True, timeout=60).stdout)


assert 'LIVIANA' not in original
assert os.path.getsize(a) == bo, 'la original no pesa lo dicho'
assert os.path.getsize(b) == bl, 'la liviana no pesa lo dicho'
da, db = dur(a), dur(b)
assert abs(da - db) < 0.5, ('duracion distinta', da, db)
print('coincide todo:', round(da), 's', round(db), 's')
if '--si' not in sys.argv:
    sys.exit('solo miré; para borrar agrega --si')
os.remove(a)
# el NAS la manda a #recycle (a veces tarda); se quita de ahí solo ese archivo, con su mismo nombre y peso
c = os.path.join(r'\\RONNAS\video\#recycle\peliculas', carpeta, original)
for _ in range(15):
    if os.path.exists(c):
        if os.path.getsize(c) == bo:
            os.remove(c)
            print('quitada de la papelera')
        break
    time.sleep(2)
else:
    print('no apareció en la papelera en', c, '-> buscarla por nombre')
print('original sigue:', os.path.exists(a), '| liviana bien:', os.path.getsize(b) == bl)
