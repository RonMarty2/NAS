D="/volume1/video/peliculas/Duro de matar (1988)"; A="$D/Duro de matar (1988) 1080p HEVC CQ19 DTSHD-MA.subiendo"; B="$D/Duro de matar (1988) - LIVIANA"
if [ ! -e "$A" ] || [ -e "$B.mkv" ] || [ -e "$B.nfo" ]; then echo "NO HAGO NADA: falta el archivo o ya existe el nombre"; ls -la "$D"; exit 1; fi
mv -n "$A" "$B.mkv"
cat > "$B.nfo" <<'X'
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<movie>
  <title>Duro de matar - LIVIANA</title>
  <year>1988</year>
  <uniqueid default="true" type="imdb">tt0095016</uniqueid>
  <uniqueid default="false" type="tmdb">562</uniqueid>
  <lockedfields>Name</lockedfields>
</movie>
X
ls -la "$D"; cat "$B.nfo"; df -B1 --output=avail /volume1 | tail -1
