# Gera dist\ApuracaoCBS (pasta com o .exe) e dist\ApuracaoCBS.zip.
# Uso (na raiz do projeto):  powershell -ExecutionPolicy Bypass -File empacotar\montar-pacote.ps1
$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $PSScriptRoot
Set-Location $raiz
# Um zip antigo nunca pode sobrar como se fosse desta compilação.
if (Test-Path dist\ApuracaoCBS.zip) { Remove-Item dist\ApuracaoCBS.zip -Force }
if (Test-Path dist\ApuracaoCBS.zip.sha256) { Remove-Item dist\ApuracaoCBS.zip.sha256 -Force }

# Ambiente próprio de empacotamento: não mexe no Python global.
$py = Join-Path $raiz ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    $venv = Join-Path $raiz "build\venv-empacotar"
    if (-not (Test-Path $venv)) { python -m venv $venv; if ($LASTEXITCODE -ne 0) { throw "Não foi possível criar o ambiente virtual." } }
    $py = Join-Path $venv "Scripts\python.exe"
}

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
Copy-Item docs\GUIA-DO-USUARIO.md dist\ApuracaoCBS\GUIA-DO-USUARIO.md -Force

# O pacote precisa abrir e achar telas, schemas, dependências e cofre antes de ser entregue.
# O diagnóstico usa uma pasta temporária, não a pasta de dados de quem compila.
$pastaDiag = Join-Path $env:TEMP "apuracao_cbs_diagnostico"
& dist\ApuracaoCBS\ApuracaoCBS.exe --diagnostico --pasta-dados $pastaDiag
if ($LASTEXITCODE -ne 0) { throw "O diagnóstico do pacote falhou; não gerei o .zip." }

if (Test-Path dist\ApuracaoCBS.zip) { Remove-Item dist\ApuracaoCBS.zip }
Compress-Archive -Path dist\ApuracaoCBS -DestinationPath dist\ApuracaoCBS.zip
$hash = (Get-FileHash dist\ApuracaoCBS.zip -Algorithm SHA256).Hash.ToLower()
$hashExe = (Get-FileHash dist\ApuracaoCBS\ApuracaoCBS.exe -Algorithm SHA256).Hash.ToLower()
"$hash  ApuracaoCBS.zip`n$hashExe  ApuracaoCBS\ApuracaoCBS.exe" | Set-Content dist\ApuracaoCBS.zip.sha256 -Encoding ascii
Write-Host "Pronto: dist\ApuracaoCBS.zip"
Write-Host "SHA-256 do zip: $hash"
Write-Host "SHA-256 do .exe: $hashExe  (divulgue junto com o arquivo; dist\ApuracaoCBS.zip.sha256)"
