# Embeds the language transforms of an MSI in it, the way Windows SDK's WiSubStg.vbs and WiLangId.vbs do: each .mst
# becomes a substorage named by its LCID (and by every regional LCID of the culture) and the Template summary property
# lists every LCID, so that Windows Installer applies the transform that matches the Windows interface language.
#   scripts/embed-windows-transforms.ps1 -Msi <package.msi> -Cultures packaging\windows\cultures.json -Transforms <folder of <culture>.mst>
# Uses the WindowsInstaller COM object (Windows only; verified by CI with scripts/verify-windows-languages.ps1).
param(
    [Parameter(Mandatory = $true)][string]$Msi,
    [Parameter(Mandatory = $true)][string]$Cultures,
    [Parameter(Mandatory = $true)][string]$Transforms
)
$ErrorActionPreference = "Stop"
$entries = Get-Content $Cultures -Raw -Encoding UTF8 | ConvertFrom-Json
$installer = New-Object -ComObject WindowsInstaller.Installer
$database = $installer.OpenDatabase((Resolve-Path $Msi).Path, 1)   # msiOpenDatabaseModeTransact
$view = $database.OpenView("SELECT ``Name``, ``Data`` FROM ``_Storages``")
$view.Execute()
$lcids = [System.Collections.Generic.List[int]]::new()
foreach ($entry in $entries) {
    $lcids.Add([int]$entry.lcid)
    if ($entry.culture -eq "en-US") { continue }
    $transform = (Resolve-Path (Join-Path $Transforms "$($entry.culture).mst")).Path
    foreach ($lcid in @([int]$entry.lcid) + @($entry.extraLcids | ForEach-Object { [int]$_ })) {
        if ($lcid -ne [int]$entry.lcid) { $lcids.Add($lcid) }
        $record = $installer.CreateRecord(2)
        $record.StringData(1) = [string]$lcid
        $record.SetStream(2, $transform)
        $view.Modify(3, $record)   # msiViewModifyAssign
    }
}
$view.Close()
# The summary Template is "<platform>;<LCID>,<LCID>...": keep the platform the package already declares.
$summary = $database.SummaryInformation(1)
$platform = ([string]$summary.Property(7)).Split(";")[0]
$summary.Property(7) = "$platform;" + (($lcids | Select-Object -Unique) -join ",")
$summary.Persist()
$database.Commit()
"embedded $($lcids.Count) language ids in $Msi"
