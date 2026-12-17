# The first pass only diagnoses. Changes require a choice, then administrator consent.
[CmdletBinding()]
param(
    [ValidateSet('Check','Allow','Remove')] [string]$Mode = 'Check',
    [ValidateRange(0,49151)] [int]$Port = 0,
    [int]$InterfaceIndex = 0,
    [ValidateSet('Private','Public')] [string]$Profile = 'Private',
    [switch]$ReportOnly
)
$ErrorActionPreference = 'Stop'
$exe = Join-Path $PSScriptRoot 'strikers.exe'
if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Run Hosting Setup beside strikers.exe.' }
if ($Port -eq 0) {
    $Port = 41210
    $ini = Join-Path $PSScriptRoot 'strikers.ini'
    if (Test-Path -LiteralPath $ini) {
        foreach ($line in Get-Content -LiteralPath $ini) {
            if ($line -match '^\s*(?:STRIKERS_)?online_port\s*=\s*(\d+)\s*(?:#.*)?$') { $Port = [int]$Matches[1] }
        }
    }
    if (!$ReportOnly) {
        $choice = Read-Host "Host UDP port from Invite player (Enter for $Port)"
        if ($choice) { $Port = [int]$choice }
    }
}
if ($Port -lt 1025 -or $Port -gt 49151) { throw 'Choose a port from 1025 through 49151.' }
$networks = @(Get-NetConnectionProfile | Where-Object {
    $_.NetworkCategory -in 'Public','Private' -and $_.IPv4Connectivity -ne 'Disconnected'
})
if (!$InterfaceIndex) {
    if ($networks.Count -ne 1) {
        $networks | Format-Table InterfaceIndex,InterfaceAlias,NetworkCategory | Out-Host
        if (!$networks.Count -or $ReportOnly) { throw 'Select one active home network by interface index.' }
        $InterfaceIndex = [int](Read-Host 'Interface index for your home connection')
    } else { $InterfaceIndex = $networks[0].InterfaceIndex }
}
$net = @($networks | Where-Object InterfaceIndex -eq $InterfaceIndex)
if ($net.Count -ne 1) { throw 'Selected connection is unavailable.' }
$alias = $net[0].InterfaceAlias
if ($Mode -eq 'Check') { $Profile = [string]$net[0].NetworkCategory }
if ($Profile -ne $net[0].NetworkCategory -or $alias -match '[*?\[\]]') { throw 'Connection changed or ambiguous. Run setup again.' }
$policy = Get-NetFirewallProfile -Name $Profile -PolicyStore ActiveStore
$bytes = [Text.Encoding]::UTF8.GetBytes($exe.ToLowerInvariant())
$id = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-','')
$name = "Strikers-Host-$id"
$others = @("1-$($Port-1)", "$($Port+1)-65535")
function Test-PortScope($ports) {
    foreach ($part in $ports) {
        if ($part -eq 'Any' -or $part -eq "$Port") { return $true }
        if ($part -match '^(\d+)-(\d+)$' -and $Port -ge [int]$Matches[1] -and $Port -le [int]$Matches[2]) { return $true }
    }
    return $false
}
function Get-GameRules {
    Get-NetFirewallApplicationFilter -PolicyStore ActiveStore -Program $exe -ErrorAction SilentlyContinue |
        Where-Object Program -eq $exe | Get-NetFirewallRule | Where-Object Direction -eq Inbound
}
function Get-LocalPortRule($ruleName) {
    # Change only the persistent local definition, never a policy-supplied rule.
    $local = @(Get-NetFirewallApplicationFilter -PolicyStore PersistentStore -Program $exe |
        Where-Object Program -eq $exe | Get-NetFirewallRule | Where-Object {
            $_.Name -eq $ruleName -and $_.Action -eq 'Block' -and $_.Direction -eq 'Inbound'
        })
    if ($local.Count -ne 1) { throw 'The local block rule changed. Run setup again.' }
    $local[0] | Get-NetFirewallPortFilter
}
$rules = @(Get-GameRules)
$owned = @($rules | Where-Object Name -eq $name)
$blocks = @()
Write-Host "Checking $exe on $alias ($Profile), UDP $Port"
foreach ($rule in $rules) {
    if ($rule.Enabled -ne 'True' -or ($rule.Profile -ne 'Any' -and "$($rule.Profile)" -notmatch $Profile)) { continue }
    $filter = $rule | Get-NetFirewallPortFilter
    if ($filter.Protocol -notin 'Any','UDP',17 -or !(Test-PortScope $filter.LocalPort)) { continue }
    Write-Host "Matching app rule $($rule.Action) - $($rule.DisplayName)"
    if ($rule.Action -eq 'Block') { $blocks += $rule }
}
if ($blocks.Count) { Write-Warning 'A block takes priority over an allow rule.' }
if (!$rules.Count) { Write-Host 'No app rules found. Incoming connections may be blocked.' }
if ($Mode -eq 'Check') {
    $bound = @(Get-NetUDPEndpoint -LocalPort $Port -ErrorAction SilentlyContinue)
    foreach ($socket in $bound) {
        if ((Get-Process -Id $socket.OwningProcess -ErrorAction SilentlyContinue).Path -eq $exe) {
            Write-Host 'This game is listening.'
        } else { Write-Warning 'Another process uses this port. Try another port in Online settings.' }
    }
    if (!$bound.Count) { Write-Host 'No room is listening on this port yet.' }
    Write-Host "Inbound default $($policy.DefaultInboundAction). Only a remote join confirms connectivity."
    if ($ReportOnly) { return }
    if ($owned.Count) {
        Write-Host 'Remove the existing setup rule before changing port or moving the game.'
        if ((Read-Host 'Type REMOVE to undo Hosting Setup, or Enter to exit') -ne 'REMOVE') { return }
        $Mode = 'Remove'
    } else {
        Write-Host "Only host on a trusted network. Allow this executable to receive UDP $Port from the internet on $alias ($Profile)."
        Write-Host 'A Windows prompt block for this app and profile will keep blocking all other UDP ports.'
        if ((Read-Host 'Type ALLOW to proceed, or Enter to exit') -ne 'ALLOW') { return }
        $Mode = 'Allow'
    }
    $arguments = '-NoProfile -File "{0}" -Mode {1} -Port {2} -InterfaceIndex {3} -Profile {4}' -f $PSCommandPath,$Mode,$Port,$InterfaceIndex,$Profile
    $child = Start-Process -FilePath "$PSHOME\powershell.exe" -ArgumentList $arguments -Verb RunAs -Wait -PassThru -WindowStyle Hidden
    if ($child.ExitCode -ne 0) { throw 'Setup stopped. Check for a managed firewall or conflicting custom block. No broad exception was requested.' }
    Write-Host "Completed $Mode. Run Hosting Setup again to check the active rules."
    return
}
if ($Mode -eq 'Remove') {
    if ($owned.Count -ne 1) { throw 'No managed rule found.' }
    $managed = $owned[0]
    if ($managed.Description -match '^Restore (UDP Query User\{[a-f0-9-]+\}.+)$') {
        $original = $Matches[1]
        $prior = @($rules | Where-Object Name -eq $original)
        $previous = [int]($managed | Get-NetFirewallPortFilter).LocalPort
        if ($prior.Count -eq 1 -and $prior[0].Action -eq 'Block') {
            $pf = Get-LocalPortRule $original
            if ($pf.Protocol -eq 'UDP' -and ($pf.LocalPort -join ',') -eq "1-$($previous-1),$($previous+1)-65535") {
                $pf | Set-NetFirewallPortFilter -LocalPort Any
            }
        }
    }
    Remove-NetFirewallRule -Name $name
    return
}
if ($owned.Count -or $blocks.Count -gt 1 -or $policy.AllowLocalFirewallRules -eq 'False' -or
    $policy.AllowInboundRules -eq 'False' -or $policy.DefaultInboundAction -ne 'Block') {
    throw 'Existing rules or policy prevent automatic setup.'
}
$description = 'Strikers hosting'
if ($blocks.Count) {
    $rule = $blocks[0]
    $pf = Get-LocalPortRule $rule.Name
    if ($rule.Name -notmatch '^UDP Query User\{[a-f0-9-]+\}' -or $rule.Profile -ne $Profile -or
        $rule.PolicyStoreSourceType -ne 'Local' -or $pf.Protocol -ne 'UDP' -or
        @($pf.LocalPort).Count -ne 1 -or $pf.LocalPort -ne 'Any') {
        throw 'Custom block found. Leaving it untouched.'
    }
    $description = "Restore $($rule.Name)"
}
New-NetFirewallRule -Name $name -DisplayName "Strikers hosting (UDP $Port)" -Description $description -Program $exe -Profile $Profile -InterfaceAlias $alias -Direction Inbound -Action Allow -Protocol UDP -LocalPort $Port | Out-Null
try {
    if ($blocks.Count) { $pf | Set-NetFirewallPortFilter -LocalPort $others }
} catch {
    Remove-NetFirewallRule -Name $name
    throw
}
