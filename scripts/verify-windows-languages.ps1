# Fails (exit code 1) unless the MSI carries a language transform for every LCID of packaging\windows\cultures.json
# and its Template summary property lists them all, so that Windows Installer shows the Windows language by itself.
#   scripts/verify-windows-languages.ps1 -Msi <package.msi> -Cultures packaging\windows\cultures.json
param(
    [Parameter(Mandatory = $true)][string]$Msi,
    [Parameter(Mandatory = $true)][string]$Cultures
)
$ErrorActionPreference = "Stop"
$entries = Get-Content $Cultures -Raw -Encoding UTF8 | ConvertFrom-Json
$installer = New-Object -ComObject WindowsInstaller.Installer
$database = $installer.OpenDatabase((Resolve-Path $Msi).Path, 0)   # msiOpenDatabaseModeReadOnly
$template = [string]$database.SummaryInformation(0).Property(7)
$listed = $template.Split(";")[1].Split(",")
$view = $database.OpenView("SELECT ``Name`` FROM ``_Storages``")
$view.Execute()
$storages = @()
while ($record = $view.Fetch()) { $storages += $record.StringData(1) }
$view.Close()
$failures = @()
foreach ($entry in $entries | Where-Object { $_.culture -ne "en-US" }) {
    foreach ($lcid in @([int]$entry.lcid) + @($entry.extraLcids | ForEach-Object { [int]$_ })) {
        if ($storages -notcontains [string]$lcid) { $failures += "$($entry.culture): no substorage $lcid" }
        if ($listed -notcontains [string]$lcid) { $failures += "$($entry.culture): $lcid is not in the Template property" }
    }
}
if ($listed -notcontains "1033") { $failures += "the Template property lacks the package's own language 1033" }
"Template: $template"
"language substorages: $(($storages | Where-Object { $_ -match '^\d+$' }).Count)"
if ($failures) { $failures | ForEach-Object { Write-Error $_ -ErrorAction Continue }; exit 1 }
"every language of cultures.json is embedded and listed"
