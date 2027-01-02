from pathlib import Path
T = Path("C:/SynologyDrive/SynologyDrive/NAS/herramientas_compresion"); raw = (T/"tanda.py").read_bytes(); crlf = b"\r\n" in raw
x = raw.decode("utf-8").replace("\r\n", "\n")
def c(a, b):
    global x
    assert x.count(a) == 1, (x.count(a), a[:80]); x = x.replace(a, b)
c("import ctypes, hashlib, json, os, re,", "import ctypes, hashlib, json, os, queue, re,")
# --- subir: avance propio, limpia lo que deja a medias y reconoce una ya subida
c('''    if libre_nas() - tam < 75e9: est(k,''', '''    ya = nas(f"test -e {Q(base + '.mkv')}")[0] == 0  # se corto despues de ponerle el nombre final: si es la misma, solo falta anotarla
    if ya:
        h = nas(f"nice -n 19 sha256sum {Q(base + '.mkv')}")[1].split()
        if not h: raise RuntimeError("el NAS no dio la huella")
        if h[0].lstrip("\\\\") != est(k)["controlada"]: raise Apartar("ya existe ese nombre en el NAS")
    if not ya and libre_nas() - tam < 75e9: est(k,''')
c('''    if nas(f"test -e {Q(base + '.mkv')}")[0] == 0: raise Apartar("ya existe ese nombre en el NAS")
    for _ in range(5):
''', '''    for _ in range(0 if ya else 5):
''')
c('''        except BaseException: p.kill(); raise
        p.wait(); avance("video", f"{k}: comparando''', '''        except BaseException: p.kill(); p.wait(); nas(f"rm -f {Q(base + '.subiendo')}"); raise
        p.wait(); avance("subida", f"{k}: comparando''')
c('''mira(d); avance("video", f"{k}: subiendo''', '''mira(d); avance("subida", f"{k}: subiendo''')
c('''    else: raise RuntimeError("no logre subirla igual; quedo «.subiendo» en su carpeta")''', '''    else:
        if not ya: raise RuntimeError("no logre subirla igual; quedo «.subiendo» en su carpeta")''')
c('''nas(f"mv -n {Q(base + '.subiendo')} {Q(base + '.mkv')} && stat''', '''nas(("" if ya else f"mv -n {Q(base + '.subiendo')} {Q(base + '.mkv')} && ") + f"stat''')
# --- fila propia para subir
c('''    h = threading.Thread(target=copias, daemon=True); h.start(); h2 = threading.Thread(target=revisiones, daemon=True); h2.start(); anotar()
''', '''    cola = queue.Queue(); parada = threading.Event()
    def subidas():  # fila propia, de a una: la tarjeta sigue con la otra pelicula mientras esta sube
        try:
            while (k := cola.get()) is not None: mira(B / "x"); intenta(k, subir); anotar(); di(f"{k}: FIN")
        except Parar: parada.set()
    h = threading.Thread(target=copias, daemon=True); h.start(); h2 = threading.Thread(target=revisiones, daemon=True); h2.start(); h3 = threading.Thread(target=subidas, daemon=True); h3.start(); anotar()
''')
c('''                if intenta(k, convertir, auds): intenta(k, subir)
            anotar(); di(f"{k}: FIN")
        di("TANDA TERMINADA")
    except Parar: di("PARADA a pedido"); h.join(60); h2.join(60)
''', '''                if intenta(k, convertir, auds): anotar(); cola.put(k); continue  # el FIN lo dice la fila de subida
            anotar(); di(f"{k}: FIN")
        cola.put(None); h3.join()
        if parada.is_set(): raise Parar()
        di("TANDA TERMINADA")
    except Parar: di("PARADA a pedido"); cola.put(None); h.join(60); h2.join(60); h3.join(900)  # si ya compara la huella en el NAS, la deja terminar
''')
# --- peso con trozos antes de copiar
c("def convertir(k, m, auds):\n", (Path(__file__).parent/"peso_antes.txt").read_text(encoding="utf-8") + "def convertir(k, m, auds):\n")
c("""            for k, _, _ in PELIS:
                copiada[k] = bool(est(k).get("apartada") or est(k).get("subida")) or intenta(k, traer)""", """            for k, _, auds in PELIS:
                copiada[k] = bool(est(k).get("apartada") or est(k).get("subida")) or (intenta(k, peso_antes, auds) or not est(k).get("apartada")) and intenta(k, traer)""")
q = T/"tanda_subida_aparte_0201.py"; q.write_bytes((x.replace("\n", "\r\n") if crlf else x).encode("utf-8")); compile(x, str(q), "exec"); print("copia lista")
