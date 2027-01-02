import json, os, shlex, sys, subprocess as s
from pathlib import Path
B = Path(os.environ['LOCALAPPDATA']) / 'Temp/pelis8'
SSH = ['ssh', '-i', str(Path.home() / '.ssh/id_ed25519_nas'), '-o', 'BatchMode=yes', '-o', 'LogLevel=ERROR', '-o', 'HostKeyAlias=100.112.204.87', 'RND261190@192.168.100.216']


def nas(c):
    return s.run(SSH + [c], capture_output=True, stdin=s.DEVNULL).stdout.decode('utf-8', 'replace').strip()


k = sys.argv[1]
assert k in ('juegos', 'alien', 'fnaf', 'inframundo5')
m = next(x for x in json.loads((B / 'tanda2.json').read_text(encoding='utf-8')) if x['clave'] == k)
e = json.loads((B / k / 'estado.json').read_text(encoding='utf-8'))
log = (B / 'tanda.txt').read_text(encoding='utf-8', errors='replace').splitlines()
orig = '/volume1/video/' + m['ruta']
car, nom = m['ruta'].rsplit('/', 1)[0], m['ruta'].split('/')[-2]
liv = '/volume1/video/' + car + '/' + nom + ' - LIVIANA.mkv'
q = shlex.quote
h = (nas('sha256sum ' + q(liv)).split() or [''])[0].lstrip('\\')
c = {'en_el_nas': any(f' {k}: EN EL NAS' in l for l in log),
     'control_sin_fallas': any(f' {k}: control:' in l and l.endswith('fallas []') for l in log),
     'tamano': nas('stat -c %s ' + q(liv)) == str(e.get('tam')),
     'huella': h == e.get('controlada'),
     'duracion': abs(e.get('dur_final', 0) - m['dur']) < 0.6,
     'cuadros': abs(e.get('cuadros_final', 0) - e.get('cuadros', -9)) <= 1,
     'original_igual': nas('stat -c %s ' + q(orig)) == str(m['tam']) and orig != liv}
print(c)
if all(c.values()) and '--borrar' in sys.argv:
    print('rm', s.run(SSH + ['rm -- ' + q(orig) + ' && echo BORRADA'], capture_output=True, stdin=s.DEVNULL))
    print(nas('ls -l ' + q('/volume1/video/' + car) + '; df -h /volume1 | tail -1'))
