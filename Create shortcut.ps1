$appRoot = $PSScriptRoot
$pythonw = (Get-Command pythonw -ErrorAction Stop).Source
$desktop = [Environment]::GetFolderPath('Desktop')
$legacy = Join-Path $desktop 'Model Download Manager.bat.lnk'
$destination = if (Test-Path -LiteralPath $legacy) { $legacy } else {
    Join-Path $desktop 'Model Download Manager.lnk'
}
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($destination)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '"' + (Join-Path $appRoot 'app.py') + '"'
$shortcut.WorkingDirectory = $appRoot
$shortcut.IconLocation = (Join-Path $appRoot 'assets\mdm.ico') + ',0'
$shortcut.Description = 'Model Download Manager'
$shortcut.Save()
Write-Output "Updated desktop shortcut: $destination"
