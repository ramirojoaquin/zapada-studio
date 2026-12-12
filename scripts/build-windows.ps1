# Builds the per-user MSI of Zapada Studio on Windows (GitHub Actions windows-2025; untested outside CI).
#   scripts/build-windows.ps1 -Work <folder> -Manifests <engine manifests> -MsysRoot <MSYS2 root>
# Needs Python 3.12 with uv (uv sync), the MSVC tools on PATH (vcvars), WiX v7 (dotnet tool) and an MSYS2 with
# mingw-w64-ucrt-x86_64-rubberband and mingw-w64-ucrt-x86_64-ntldd installed.
param(
    [Parameter(Mandatory = $true)][string]$Work,
    [Parameter(Mandatory = $true)][string]$Manifests,
    [Parameter(Mandatory = $true)][string]$MsysRoot
)
$ErrorActionPreference = "Stop"
$Repository = Split-Path -Parent $PSScriptRoot
$Sources = Join-Path $Work "sources"
$Native = Join-Path $Work "native-windows"
$Bundle = Join-Path $Work "bundle"
$Version = (python "$Repository\scripts\check-release-version.py")
if ($LASTEXITCODE) { throw "the tag, pyproject.toml and CHANGELOG.md do not agree on the version" }

python "$Repository\scripts\fetch-sources.py" $Sources --platform win32
if ($LASTEXITCODE) { throw "fetch-sources failed" }

Remove-Item -Recurse -Force $Native -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$Native\lib", "$Native\bin", "$Work\unpacked" | Out-Null
foreach ($archive in "libmpv-windows.zip", "ffmpeg-windows.zip", "fluidsynth-windows.zip", "sfizz-windows.zip") {
    Expand-Archive -Force (Join-Path $Sources $archive) (Join-Path "$Work\unpacked" $archive)
}
Copy-Item "$Work\unpacked\libmpv-windows.zip\libmpv-2.dll" "$Native\lib\"
$ffmpeg = Get-ChildItem "$Work\unpacked\ffmpeg-windows.zip" -Directory | Select-Object -First 1
Copy-Item "$($ffmpeg.FullName)\bin\*.dll" "$Native\lib\"
Copy-Item "$($ffmpeg.FullName)\bin\ffmpeg.exe", "$($ffmpeg.FullName)\bin\ffprobe.exe" "$Native\bin\"
$fluidsynth = Get-ChildItem "$Work\unpacked\fluidsynth-windows.zip" -Directory | Select-Object -First 1
Copy-Item "$($fluidsynth.FullName)\bin\*.dll" "$Native\lib\"
Copy-Item "$($fluidsynth.FullName)\bin\fluidsynth.exe" "$Native\bin\"
Copy-Item "$Work\unpacked\sfizz-windows.zip\bin\Release\sfizz.dll" "$Native\lib\"
Copy-Item "$Work\unpacked\sfizz-windows.zip\bin\Release\sfizz_render.exe" "$Native\bin\"

# Rubber Band from MSYS2, with the DLLs it needs from the same toolchain (ntldd -R lists them).
$ucrt = Join-Path $MsysRoot "ucrt64\bin"
$rubberband = Get-ChildItem "$ucrt\librubberband-*.dll" | Select-Object -First 1
Copy-Item $rubberband.FullName "$Native\lib\"
& "$ucrt\ntldd.exe" -R $rubberband.FullName | ForEach-Object {
    if ($_ -match "=>\s+(.+\\ucrt64\\bin\\[^\s]+\.dll)") { Copy-Item $Matches[1] "$Native\lib\" -Force }
}

python "$Repository\scripts\build-bundle.py" $Bundle --platform win32 --sources $Sources --native $Native --manifests $Manifests
if ($LASTEXITCODE) { throw "build-bundle failed" }

# The Visual C++ runtime next to python.exe (app-local deployment, allowed by its license): the engines' PyTorch
# needs msvcp140.dll and vcomp140.dll, which a freshly installed Windows does not have. vcvars sets VCToolsRedistDir.
$crt = Get-ChildItem "$env:VCToolsRedistDir\x64" -Directory -Filter "Microsoft.VC14*.CRT" | Select-Object -First 1
$openMp = Get-ChildItem "$env:VCToolsRedistDir\x64" -Directory -Filter "Microsoft.VC14*.OpenMP" | Select-Object -First 1
if (-not $crt -or -not $openMp) { throw "the Visual C++ runtime was not found in VCToolsRedistDir" }
Copy-Item "$($crt.FullName)\*.dll", "$($openMp.FullName)\*.dll" "$Bundle\python\" -Force

# The launcher, with python312.dll delay-loaded from python\.
cl /nologo /O2 /DUNICODE /D_UNICODE "/I$Bundle\python\include" "$Repository\packaging\launcher\launcher.c" `
    "/Fe:$Bundle\Zapada Studio.exe" /link "/LIBPATH:$Bundle\python\libs" python312.lib delayimp.lib user32.lib `
    /DELAYLOAD:python312.dll /SUBSYSTEM:WINDOWS
if ($LASTEXITCODE) { throw "the launcher did not compile" }
Remove-Item "$Bundle\launcher.obj" -ErrorAction SilentlyContinue

& "$Bundle\python\python.exe" -c "from PIL import Image; Image.open(r'$Repository\assets\brand\png\zapada-icon-256.png').save(r'$Bundle\zapada.ico', sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])"

# WiX v7 asks to accept its license; the Open Source Maintenance Fee does not apply under USD 10,000 a year.
$Msi = Join-Path $Work "Zapada-Studio-$Version-x64.msi"
wix build -acceptEula wix7 -arch x64 -d "BundleDir=$Bundle" -d "Version=$Version" -o $Msi "$Repository\packaging\windows\zapada.wxs"
if ($LASTEXITCODE) { throw "wix build failed" }
Get-Item $Msi | Format-List Name, Length
