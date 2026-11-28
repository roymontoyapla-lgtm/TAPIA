# ---------------------------------------------------------------
#  TAPIA - crea el acceso directo del escritorio
#
#  Uso: clic derecho sobre este fichero -> "Ejecutar con PowerShell"
#  (o bien:  powershell -ExecutionPolicy Bypass -File crear_acceso_directo.ps1)
# ---------------------------------------------------------------

$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $PSScriptRoot

# pythonw.exe arranca sin ventana de consola
$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if ($python) {
    $pythonw = Join-Path (Split-Path -Parent $python) "pythonw.exe"
} else {
    $pythonw = (Get-Command pyw -ErrorAction SilentlyContinue).Source
}

if (-not $pythonw -or -not (Test-Path $pythonw)) {
    Write-Host ""
    Write-Host "No se encuentra pythonw.exe." -ForegroundColor Red
    Write-Host "Instala Python desde python.org marcando Add Python to PATH."
    Write-Host ""
    Read-Host "Pulsa Enter para salir"
    exit 1
}

$escritorio = [Environment]::GetFolderPath("Desktop")
$destino    = Join-Path $escritorio "TAPIA.lnk"
$icono      = Join-Path $raiz "Tapia_logo.ico"

$shell = New-Object -ComObject WScript.Shell
$acceso = $shell.CreateShortcut($destino)
$acceso.TargetPath       = $pythonw
$acceso.Arguments        = ("`"" + (Join-Path $raiz "scripts\tapia_app.py") + "`"")
$acceso.WorkingDirectory = $raiz
$acceso.Description      = "TAPIA - Triaje Automatizado por IA"
if (Test-Path $icono) { $acceso.IconLocation = $icono }
$acceso.Save()

Write-Host ""
Write-Host "Acceso directo creado en el escritorio: TAPIA" -ForegroundColor Green
Write-Host "Doble clic y se abre en su propia ventana, sin consola."
Write-Host ""
Read-Host "Pulsa Enter para salir"
