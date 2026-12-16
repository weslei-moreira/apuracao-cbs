# Gera dist\ApuracaoCBS (pasta com o .exe) e dist\ApuracaoCBS.zip.
# Uso (na raiz do projeto):  powershell -ExecutionPolicy Bypass -File empacotar\montar-pacote.ps1
$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $PSScriptRoot
Set-Location $raiz
$py = Join-Path $raiz ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

& $py -m pip install --quiet -e . pyinstaller
if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar as dependências." }

& $py -m PyInstaller --noconfirm --clean --onedir --console --name ApuracaoCBS `
    --distpath dist --workpath build\pyinstaller --specpath build `
    --paths src --collect-data apuracao_cbs --collect-submodules uvicorn `
    --hidden-import keyring.backends.Windows --copy-metadata keyring `
    empacotar\entrada.py
if ($LASTEXITCODE -ne 0) { throw "O PyInstaller falhou." }

Copy-Item empacotar\LEIA-ME.txt dist\ApuracaoCBS\LEIA-ME.txt -Force
Copy-Item LICENSE dist\ApuracaoCBS\LICENSE -Force

# O pacote precisa abrir e achar telas, schemas e cofre antes de ser entregue.
& dist\ApuracaoCBS\ApuracaoCBS.exe --diagnostico
if ($LASTEXITCODE -ne 0) { throw "O diagnóstico do pacote falhou; não gerei o .zip." }

if (Test-Path dist\ApuracaoCBS.zip) { Remove-Item dist\ApuracaoCBS.zip }
Compress-Archive -Path dist\ApuracaoCBS -DestinationPath dist\ApuracaoCBS.zip
Write-Host "Pronto: dist\ApuracaoCBS.zip"
