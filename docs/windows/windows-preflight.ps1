# Read-only candidate preflight; no installs, network, secrets or launched applications.
$ErrorActionPreference = 'SilentlyContinue'
Write-Output 'NOVA Windows preflight (read-only; not an installation)'
Write-Output ("Windows: " + [Environment]::OSVersion.VersionString)
Write-Output ("64-bit OS: " + [Environment]::Is64BitOperatingSystem)
$py = Get-Command python -ErrorAction SilentlyContinue
if ($py) { Write-Output ("Python executable found: " + $py.Name) } else { Write-Output 'Python command not found' }
$roots = @('HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients','HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients','HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients')
$found = $false
foreach ($root in $roots) {
  if (Test-Path $root) {
    foreach ($item in (Get-ChildItem $root)) {
      $p = Get-ItemProperty $item.PSPath
      if ($p.name -match 'WebView2') {
        Write-Output ("WebView2 registration: " + $p.pv)
        $found = $true
      }
    }
  }
}
if (-not $found) { Write-Output 'WebView2 registration not detected; runtime not verified' }
Write-Output 'No model, media, native launch or network test performed.'
