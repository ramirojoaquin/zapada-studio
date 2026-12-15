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
# Every COM object is released before the script ends: build-windows.ps1 runs verify-windows-languages.ps1 in the same
# process right after this one, and an object left alive keeps the MSI open and locked.
function Remove-ComObject($ComObject) {
    if ($null -ne $ComObject) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($ComObject) }
}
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
        Remove-ComObject $record
    }
}
$view.Close()
# The summary Template is "<platform>;<LCID>,<LCID>...": keep the platform the package already declares.
$summary = $database.SummaryInformation(1)
$platform = ([string]$summary.Property(7)).Split(";")[0]
$summary.Property(7) = "$platform;" + (($lcids | Select-Object -Unique) -join ",")
$summary.Persist()
$database.Commit()
Remove-ComObject $summary
Remove-ComObject $view
Remove-ComObject $database
Remove-ComObject $installer
[GC]::Collect()
[GC]::WaitForPendingFinalizers()
"embedded $($lcids.Count) language ids in $Msi"
