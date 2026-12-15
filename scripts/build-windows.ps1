# Builds the per-user MSI of Zapada Studio on Windows (GitHub Actions windows-2025; untested outside CI).
#   scripts/build-windows.ps1 -Work <folder> -Manifests <engine manifests>
# Builds the MSI in every language of packaging\windows\cultures.json (see the end of this script).
# Needs Python 3.12 with uv (uv sync), the MSVC tools on PATH (vcvars), WiX v7 (dotnet tool) with its UI and Util extensions (wix extension add -g -acceptEula wix7 WixToolset.UI.wixext/7.0.1, and the same for WixToolset.Util.wixext/7.0.1) and CMake.
param(
    [Parameter(Mandatory = $true)][string]$Work,
    [Parameter(Mandatory = $true)][string]$Manifests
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
# Every native media library is an LGPL build with no GPL library (docs/licenses.md): the build fails if what it just
# unpacked is not. libmpv-2.dll carries its own FFmpeg inside, so its configuration strings say how both were built.
$mpvText = [System.Text.Encoding]::Latin1.GetString([System.IO.File]::ReadAllBytes("$Native\lib\libmpv-2.dll"))
$gplBuildFlags = "--enable-gpl", "--enable-nonfree", "--enable-librubberband", "--enable-libx264", "--enable-libx265", "--enable-libxvid", "--enable-libfdk-aac", "--enable-libpostproc", "--enable-libdavs2", "--enable-libxavs2", "--enable-libvidstab", "--enable-libcdio", "-Dgpl=true"
foreach ($forbidden in $gplBuildFlags) {
    if ($mpvText.Contains($forbidden)) { throw "libmpv-2.dll was built with ${forbidden}: it is not an LGPL build" }
}
if (-not $mpvText.Contains("-Dgpl=false")) { throw "libmpv-2.dll does not say it was built with -Dgpl=false" }
$ffmpegConfiguration = (& "$($ffmpeg.FullName)\bin\ffmpeg.exe" -hide_banner -buildconf) -join "`n"
if ($LASTEXITCODE) { throw "ffmpeg.exe does not run" }
foreach ($forbidden in $gplBuildFlags) {
    if ($ffmpegConfiguration.Contains($forbidden)) { throw "ffmpeg.exe was built with ${forbidden}: it is not an LGPL build" }
}
$fluidsynth = Get-ChildItem "$Work\unpacked\fluidsynth-windows.zip" -Directory | Select-Object -First 1
Copy-Item "$($fluidsynth.FullName)\bin\*.dll" "$Native\lib\"
Copy-Item "$($fluidsynth.FullName)\bin\fluidsynth.exe" "$Native\bin\"
Copy-Item "$Work\unpacked\sfizz-windows.zip\bin\Release\sfizz.dll" "$Native\lib\"
Copy-Item "$Work\unpacked\sfizz-windows.zip\bin\Release\sfizz_render.exe" "$Native\bin\"

# License check of what is really bundled: no DLL or program may be a GPL or nonfree library, none may import one (the
# imports are read with dumpbin, every file, not only the names this script copies), and every FFmpeg inside the DLLs
# (libmpv carries its own) says it is the LGPL build. The GPL or nonfree libraries: GNU readline, x264, x265, Xvid,
# Postproc, Rubber Band, libcdio, libvidstab, Davs2, Xavs2 and fdk-aac.
$gplLibraries = "readline|rubberband|postproc|x264|x265|xvid|fdk|libcdio|libvidstab|davs2|xavs2|libgdbm"
foreach ($file in Get-ChildItem "$Native\lib", "$Native\bin" -File) {
    if ($file.Name -match $gplLibraries) { throw "$($file.Name) is a GPL or nonfree library" }
    $imports = (dumpbin /nologo /dependents $file.FullName) -join "`n"
    if ($LASTEXITCODE) { throw "dumpbin could not read $($file.Name)" }
    if ($imports -match "(?im)^\s+\S*($gplLibraries)\S*\.dll") { throw "$($file.Name) imports a GPL or nonfree library" }
    if ($file.Extension -eq ".dll") {
        $text = [System.Text.Encoding]::Latin1.GetString([System.IO.File]::ReadAllBytes($file.FullName))
        foreach ($forbidden in $gplBuildFlags) {
            if ($text.Contains($forbidden)) { throw "$($file.Name) was built with ${forbidden}: it is not an LGPL build" }
        }
    }
}
Get-ChildItem "$Native\lib", "$Native\bin" -File | ForEach-Object { "bundled: $($_.Name)" }

# The pitch and tempo engine (Signalsmith Stretch, header only, vendored in native\stretch), with MSVC and the static
# C++ runtime: a single DLL with no other dependency.
$StretchBuild = Join-Path $Work "stretch-build"
cmake -S "$Repository\native\stretch" -B $StretchBuild -A x64
if ($LASTEXITCODE) { throw "cmake could not configure zapada-stretch" }
cmake --build $StretchBuild --config Release
if ($LASTEXITCODE) { throw "zapada-stretch did not build" }
Copy-Item "$StretchBuild\Release\zapada-stretch.dll" "$Native\lib\"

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
# The headers and import libraries were only needed to compile the launcher.
Remove-Item -Recurse -Force "$Bundle\python\include", "$Bundle\python\libs"

Copy-Item "$Repository\assets\brand\zapada.ico" "$Bundle\"

$bundleFiles = Get-ChildItem $Bundle -Recurse -File
"Bundle: $($bundleFiles.Count) files, $([math]::Round(($bundleFiles | Measure-Object Length -Sum).Sum / 1MB)) MB"

# One component per folder instead of one per file (WiX's Files harvest 10,500 components, which Windows Installer
# costs and registers before the first window appears).
$AppFiles = Join-Path $Work "app-files.wxs"
python "$Repository\scripts\generate-windows-files.py" $Bundle $AppFiles
if ($LASTEXITCODE) { throw "generate-windows-files failed" }

# WiX v7 asks to accept its license; the Open Source Maintenance Fee does not apply under USD 10,000 a year.
# One MSI with every language: the MSI is built once per culture (packaging\windows\cultures.json, the texts are the
# loc\zapada.<culture>.wxl files and WixUI's own), the en-US one is the package and each other culture becomes a
# language transform (.mst) that embed-windows-transforms.ps1 stores in it as a substorage named by LCID, listing the
# languages in the Template summary property. Windows Installer then applies the one matching the Windows language by
# itself. All the builds share the ProductCode, which a language transform requires.
$Msi = Join-Path $Work "Zapada-Studio-$Version-x64.msi"
$Languages = Join-Path $Work "languages"
Remove-Item -Recurse -Force $Languages -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $Languages | Out-Null
$Cultures = Get-Content "$Repository\packaging\windows\cultures.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$ProductCode = [guid]::NewGuid().ToString().ToUpper()
# Every build uses the same compression and the same cabinet cache, so the 8,109 files are compressed into a cabinet
# once (the en-US build) and the other cultures copy it instead of writing another 1.1 GB each. The intermediate folder of
# each build is removed afterwards, and the free disk space is logged so a failure shows its trend.
$CabinetCache = Join-Path $Work "cabinet-cache"
function Write-FreeSpace([string]$Label) {
    $free = [math]::Round((Get-PSDrive -Name ($Work.Substring(0, 1))).Free / 1GB, 1)
    "Free disk space ${Label}: $free GB"
}
function Build-Msi([string]$Culture, [int]$Lcid, [string]$Output) {
    $intermediate = Join-Path $Work "wix-intermediate-$Culture"
    Write-FreeSpace "before $Culture"
    wix build -acceptEula wix7 -ext WixToolset.UI.wixext -ext WixToolset.Util.wixext -arch x64 -culture $Culture -loc "$Repository\packaging\windows\loc\zapada.$Culture.wxl" `
        -d "BundleDir=$Bundle" -d "Version=$Version" -d "ProductCode={$ProductCode}" -d "ZapadaLanguage=$Lcid" `
        -cc $CabinetCache -intermediatefolder $intermediate -o $Output "$Repository\packaging\windows\zapada.wxs" $AppFiles
    $exitCode = $LASTEXITCODE
    Remove-Item -Recurse -Force $intermediate -ErrorAction SilentlyContinue
    Write-FreeSpace "after $Culture"
    if ($exitCode) { throw "wix build failed for $Culture" }
}
$Base = $Cultures | Where-Object { $_.culture -eq "en-US" }
Build-Msi $Base.culture $Base.lcid $Msi
foreach ($entry in $Cultures | Where-Object { $_.culture -ne "en-US" }) {
    # The throwaway build is only compared with the package (tables, not the cabinet), and removed afterwards.
    $Localized = Join-Path $Languages "$($entry.culture).msi"
    Build-Msi $entry.culture $entry.lcid $Localized
    wix msi transform -acceptEula wix7 -t language $Msi $Localized -out (Join-Path $Languages "$($entry.culture).mst")
    if ($LASTEXITCODE) { throw "wix msi transform failed for $($entry.culture)" }
    Remove-Item $Localized
}
& "$Repository\scripts\embed-windows-transforms.ps1" -Msi $Msi -Cultures "$Repository\packaging\windows\cultures.json" -Transforms $Languages
& "$Repository\scripts\verify-windows-languages.ps1" -Msi $Msi -Cultures "$Repository\packaging\windows\cultures.json"
Get-Item $Msi | Format-List Name, Length
