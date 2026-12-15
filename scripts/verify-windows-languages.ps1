# Fails (exit code 1) unless the MSI carries a language transform for every LCID of packaging\windows\cultures.json
# and its Template summary property lists them all, so that Windows Installer shows the Windows language by itself.
#   scripts/verify-windows-languages.ps1 -Msi <package.msi> -Cultures packaging\windows\cultures.json
param(
    [Parameter(Mandatory = $true)][string]$Msi,
    [Parameter(Mandatory = $true)][string]$Cultures
)
$ErrorActionPreference = "Stop"
$entries = Get-Content $Cultures -Raw -Encoding UTF8 | ConvertFrom-Json
function Remove-ComObject($ComObject) {
    if ($null -ne $ComObject) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($ComObject) }
}
$installer = New-Object -ComObject WindowsInstaller.Installer
$database = $installer.OpenDatabase((Resolve-Path $Msi).Path, [int]0)   # msiOpenDatabaseModeReadOnly
$summary = $database.SummaryInformation(0)
$template = [string]$summary.Property(7)
Remove-ComObject $summary
$listed = $template.Split(";")[1].Split(",")
$view = $database.OpenView("SELECT ``Name`` FROM ``_Storages``")
$view.Execute()
$storages = @()
while ($record = $view.Fetch()) { $storages += $record.StringData(1); Remove-ComObject $record }
$view.Close()
Remove-ComObject $view
Remove-ComObject $database
Remove-ComObject $installer
[GC]::Collect()
[GC]::WaitForPendingFinalizers()
$failures = @()
foreach ($entry in $entries | Where-Object { $_.culture -ne "en-US" }) {
    foreach ($lcid in @([int]$entry.lcid) + @($entry.extraLcids | ForEach-Object { [int]$_ })) {
        $hasStorage = $storages -contains [string]$lcid
        $isListed = $listed -contains [string]$lcid
        "$($entry.culture) ${lcid}: substorage $(if ($hasStorage) { 'found' } else { 'MISSING' }), Template $(if ($isListed) { 'lists it' } else { 'LACKS IT' })"
        if (-not $hasStorage) { $failures += "$($entry.culture): no substorage $lcid" }
        if (-not $isListed) { $failures += "$($entry.culture): $lcid is not in the Template property" }
    }
}
if ($listed -notcontains "1033") { $failures += "the Template property lacks the package's own language 1033" }
"Template: $template"
"language substorages: $(($storages | Where-Object { $_ -match '^\d+$' }).Count)"
if ($failures) { $failures | ForEach-Object { Write-Error $_ -ErrorAction Continue }; exit 1 }
"every language of cultures.json is embedded and listed"
