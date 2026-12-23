param([switch]$ShortcutOnly,[switch]$CheckOnly)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root
$python=Join-Path $root 'runtime\python.exe'
$base=Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
if(!(Test-Path -LiteralPath $python)){
    $python=Join-Path $root '.venv\Scripts\python.exe'
    if($ShortcutOnly){
        if(!(Test-Path -LiteralPath $python)){$python=$base}
    }else{
        if(!(Test-Path -LiteralPath $base)){
            if(Get-Command py.exe -ErrorAction SilentlyContinue){
                $base=(& py.exe -3.12 -c "import sys; print(sys.executable)")
            }
            if(!$base -or !(Test-Path -LiteralPath $base)){throw 'Install 64-bit Python 3.12 from python.org with the Python launcher, then run setup again.'}
        }
        if(!(Get-Command ffmpeg.exe -ErrorAction SilentlyContinue) -or !(Get-Command ffprobe.exe -ErrorAction SilentlyContinue)){
            throw 'Install FFmpeg and ffprobe on PATH first. See README.md.'
        }
        Write-Host 'Setting up local Python packages and the speech model...'
        if(!(Test-Path -LiteralPath $python)){
            & $base -I -m venv (Join-Path $root '.venv')
            if($LASTEXITCODE -ne 0){throw 'Could not create Python environment.'}
        }
        & $python -I -m pip install --disable-pip-version-check -r (Join-Path $root 'requirements.txt')
        if($LASTEXITCODE -ne 0){throw 'Could not install Python packages.'}
        & $python -I -c "from faster_whisper.utils import download_model;download_model('small')"
        if($LASTEXITCODE -ne 0){throw 'Could not install the speech model.'}
    }
}
$exe=Join-Path (Split-Path $python -Parent) 'pythonw.exe'
if(!(Test-Path -LiteralPath $exe)){throw 'Python runtime unavailable.'}
& $python -I -B -c "import sys,shutil;sys.path.insert(0,'cutroom');import server,cv2,yt_dlp,faster_whisper;assert shutil.which('ffmpeg') and shutil.which('ffprobe');assert (server.SKILL/'assets/fonts/Anton-Regular.ttf').is_file();print('Cutroom runtime ready.')"
if($LASTEXITCODE -ne 0){throw 'Cutroom runtime check failed.'}
if($CheckOnly){return}
$desk=[Environment]::GetFolderPath('Desktop')
$path=Join-Path $desk 'Cutroom.lnk'
$sc=New-Object -ComObject WScript.Shell
$arguments='-I -B "'+(Join-Path $root 'cutroom\server.py')+'"'
if(Test-Path -LiteralPath $path){
    $existing=$sc.CreateShortcut($path)
    if($existing.Arguments -ne $arguments){
        $path=Join-Path $desk 'Cutroom (installed).lnk'
        if((Test-Path -LiteralPath $path) -and $sc.CreateShortcut($path).Arguments -ne $arguments){throw 'A different Cutroom installation already uses both shortcut names.'}
    }
}
$link=$sc.CreateShortcut($path)
$link.TargetPath=$exe
$link.Arguments=$arguments
$link.WorkingDirectory=$root
$link.IconLocation=(Join-Path $root 'cutroom\web\cutroom.ico')+',0'
$link.Description='Cutroom local video editor'
$link.Save()
Write-Host "Created $path"
