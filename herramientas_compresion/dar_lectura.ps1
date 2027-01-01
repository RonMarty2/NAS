param([string]$Solo = '')
$r = '\\RONNAS\video\peliculas'
$sid = New-Object System.Security.Principal.SecurityIdentifier 'S-1-5-21-1198601321-337461994-2643079224-3052'
$n = [char]0xF1; $o = [char]0xF3
$L = 'Coco (2017)', "El hombre ara${n}a 2 (2004)", "El hombre ara${n}a 3 (2007)", "Juegos diab${o}licos (1982)",
     'Alien vs. Depredador (2004)', 'Poltergeist Activity (2015)', 'Fairy Tail Dragon Cry (2017)', 'La Odisea (2026)'
if ($Solo) { $L = $L | Where-Object { $_ -like "$Solo*" } }
foreach ($d in $L) {
    $p = "$r\$d\$d.mkv"
    $f = Get-Item -LiteralPath $p
    $t = $f.Length; $m = $f.LastWriteTimeUtc
    $code = 'bien'
    try {
        $acl = [System.IO.File]::GetAccessControl($p, 'Access')
        $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule $sid, 'Read', 'Allow'))
        [System.IO.File]::SetAccessControl($p, $acl)
    } catch { $code = $_.Exception.InnerException.Message }
    $f2 = Get-Item -LiteralPath $p
    $reglas = (Get-Acl -LiteralPath $p).GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]) |
        ForEach-Object { $_.IdentityReference.Value.Split('-')[-1] + ':' + $_.FileSystemRights }
    "$d | $code | igual $(($f2.Length -eq $t) -and ($f2.LastWriteTimeUtc -eq $m)) | $($reglas -join ' ; ')"
}
