# Creates "JARVIS" shortcuts on the Desktop and in the Start Menu.
#
# The shortcut targets pythonw.exe rather than python.exe -- pythonw is the
# GUI-subsystem build of the interpreter, so Windows never allocates a console
# window for it. Using python.exe here would flash a black terminal behind the
# UI and leave it open for the whole session.
#
#   powershell -ExecutionPolicy Bypass -File install_shortcut.ps1
#
# Pass -Startup to also launch JARVIS automatically at login.

param([switch]$Startup)

$ErrorActionPreference = "Stop"

$root    = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$script  = Join-Path $root "ui.py"
$icon    = Join-Path $root "jarvis.ico"

foreach ($p in @($pythonw, $script)) {
    if (-not (Test-Path $p)) { throw "Missing: $p" }
}

# Generate the icon if it is not there yet.
if (-not (Test-Path $icon)) {
    & (Join-Path $root ".venv\Scripts\python.exe") (Join-Path $root "make_icon.py")
}

$shell = New-Object -ComObject WScript.Shell

function New-JarvisShortcut([string]$Path) {
    $sc = $shell.CreateShortcut($Path)
    $sc.TargetPath       = $pythonw
    # Quoted: the project path contains a space ("TruePianos Settings").
    $sc.Arguments        = '"{0}"' -f $script
    $sc.WorkingDirectory = $root
    $sc.IconLocation     = "$icon,0"
    $sc.Description      = "JARVIS voice assistant"
    $sc.WindowStyle      = 7      # minimized; the Tk window is what you see
    $sc.Save()
    Write-Host "  created $Path"
}

$targets = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "JARVIS.lnk"),
    (Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs\JARVIS.lnk")
)
if ($Startup) {
    $targets += (Join-Path ([Environment]::GetFolderPath("Startup")) "JARVIS.lnk")
}

Write-Host "Installing JARVIS shortcuts..."
foreach ($t in $targets) {
    New-Item -ItemType Directory -Force -Path (Split-Path $t) | Out-Null
    New-JarvisShortcut $t
}

Write-Host ""
Write-Host "Done. Search the Start Menu for JARVIS, or use the Desktop icon."
if (-not $Startup) {
    Write-Host "Re-run with -Startup to also launch it at login."
}
