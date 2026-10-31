# Run this yourself in elevated PowerShell as the Windows user who owns the WSL distro.
# Does not enable Windows auto-login, change sleep settings or edit .wslconfig.
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param([string]$Distro = 'Ubuntu-24.04')

$ErrorActionPreference = 'Stop'
$name = 'GitLabAutofix-StartWSL'
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$existing = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "The existing task $name will be replaced only if you confirm."
}
Write-Host "Starts $Distro at Windows boot and holds a foreground WSL process open."
Write-Host 'Use your Windows ACCOUNT password, not your Windows Hello PIN.'
Write-Host 'Task Scheduler stores it using Windows credential protection.'
if (-not $PSCmdlet.ShouldProcess($name, "Register startup task for $user")) { return }

$secure = Read-Host 'Windows account password' -AsSecureString
$credential = New-Object System.Net.NetworkCredential('', $secure)
try {
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\wsl.exe" `
        -Argument "-d `"$Distro`" --exec /bin/sleep infinity"
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = 'PT30S'
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
        -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
        -Settings $settings -User $user -Password $credential.Password `
        -RunLevel Limited -Force | Out-Null
    Start-ScheduledTask -TaskName $name
    Write-Host "Registered $name. Verify it after the next Windows reboot."
} finally {
    $credential = $null
    $secure.Dispose()
}
