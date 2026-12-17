# Offline test only. All NetSecurity operations are replaced with in-memory rules.
$ErrorActionPreference = 'Stop'
$setup = Join-Path $PSScriptRoot 'HostingSetup.ps1'
$game = Join-Path $PSScriptRoot 'strikers.exe'
$state = @{ Rules = @(); Writes = 0 }
function Test-Path($LiteralPath,$PathType) { return $LiteralPath -eq $game }
function Get-NetConnectionProfile {
    [pscustomobject]@{NetworkCategory='Public';InterfaceAlias='Test';InterfaceIndex=4;IPv4Connectivity='Internet'}
}
function Get-NetFirewallProfile {
    [pscustomobject]@{DefaultInboundAction='Block';AllowLocalFirewallRules='True';AllowInboundRules='True'}
}
function Get-NetFirewallApplicationFilter($Program,$PolicyStore,$ErrorAction) { $state.Rules }
function Get-NetFirewallRule { process { $_ } }
function Get-NetFirewallPortFilter { process { $_.Filter } }
function Set-NetFirewallPortFilter($LocalPort) {
    process {
        if ($state.Fail) { throw 'Simulated policy refusal' }
        $_.LocalPort = $LocalPort
        $state.Writes++
    }
}
function New-NetFirewallRule($Name,$DisplayName,$Description,$Program,$Profile,$InterfaceAlias,$Direction,$Action,$Protocol,$LocalPort) {
    if ($Program -ne $game -or $Profile -ne 'Public' -or $InterfaceAlias -ne 'Test' -or
        $Direction -ne 'Inbound' -or $Action -ne 'Allow' -or $Protocol -ne 'UDP' -or $LocalPort -ne 41212) {
        throw 'Incorrect exception scope'
    }
    $state.Rules += [pscustomobject]@{Name=$Name; DisplayName=$DisplayName; Description=$Description;
        Program=$Program; Profile=$Profile; Direction=$Direction; Action=$Action; Enabled='True'
        Filter=[pscustomobject]@{Protocol=$Protocol;LocalPort=$LocalPort}}
    $state.Writes++
}
function Remove-NetFirewallRule($Name) {
    $state.Rules = @($state.Rules | Where-Object Name -ne $Name)
    $state.Writes++
}
function Get-NetUDPEndpoint {}
function Start-Process { throw 'Tests must never elevate' }
function Invoke-HostingTest($mode) {
    & $setup -Mode $mode -Port 41212 -Profile Public -InterfaceIndex 4 -ReportOnly:($mode -eq 'Check')
}
$block = [pscustomobject]@{
    Name="UDP Query User{aabbccdd-1234-4321-1abc-001122334455}$game"
    Program=$game; Direction='Inbound'; Action='Block'; Profile='Public'; Enabled='True'
    PolicyStoreSourceType='Local'; Filter=[pscustomobject]@{Protocol='UDP';LocalPort='Any'}
}
$state.Rules = @($block)
Invoke-HostingTest Check
if ($state.Writes) { throw 'Read-only mode modified rules' }
Invoke-HostingTest Allow
if ($state.Rules.Count -ne 2 -or ($block.Filter.LocalPort -join ',') -ne '1-41211,41213-65535') {
    throw 'Expected a single UDP exception'
}
Invoke-HostingTest Remove
if ($state.Rules.Count -ne 1 -or $block.Filter.LocalPort -ne 'Any') { throw 'Restore failed' }
$state.Fail = $true
try { Invoke-HostingTest Allow; throw 'Expected simulated refusal' }
catch { if ($_.Exception.Message -ne 'Simulated policy refusal') { throw } }
if ($state.Rules.Count -ne 1) { throw 'Rollback failed' }
$block.Name = 'Manual policy'
try { Invoke-HostingTest Allow; throw 'Custom policy should have stopped setup' }
catch { if ($_.Exception.Message -notlike 'Custom block*') { throw } }
Write-Host 'PASS report, narrow exception, removal, rollback and custom block'
