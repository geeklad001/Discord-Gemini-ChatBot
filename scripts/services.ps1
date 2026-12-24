# Windows PowerShell 5.1. Status is the default so inspecting the project never starts a service.
param(
    [ValidateSet('Status', 'Logs', 'Background', 'Terminal', 'Console')]
    [string]$Action = 'Status',
    [ValidateSet('all', 'main', 'community', 'f5')]
    [string]$Service = 'all',
    [switch]$Preview
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$logRoot = Join-Path $root 'data\service-logs'
$botPython = Join-Path $root '.venv\Scripts\python.exe'
$ttsPython = Join-Path $root '.venv_tts\Scripts\python.exe'
$names = @('f5', 'main', 'community')
if ($Service -ne 'all') { $names = @($Service) }

function Watch-ServiceLogs {
    # Also support older releases that redirected stdout and stderr at deployment.
    $folders = foreach ($base in @($logRoot, (Join-Path $root 'data\releases'))) {
        if (Test-Path -LiteralPath $base) { Get-ChildItem -LiteralPath $base -Directory }
    }
    $readers = @{}
    try {
        foreach ($name in $names) {
            $folder = $folders | Where-Object {
                Test-Path -LiteralPath (Join-Path $_.FullName "$name.out.log")
            } | Sort-Object CreationTime -Descending | Select-Object -First 1
            if (!$folder) { Write-Warning "No background logs for $name"; continue }
            Write-Host "[$name] $($folder.FullName)"
            foreach ($kind in 'out', 'err') {
                $path = Join-Path $folder.FullName "$name.$kind.log"
                if (!(Test-Path -LiteralPath $path) -or $Preview) { continue }
                $file = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite, Delete')
                $reader = [IO.StreamReader]::new($file, [Text.Encoding]::UTF8)
                $readers["$name.$kind"] = $reader
                if ($file.Length -gt 16384) {
                    [void]$file.Seek(-16384, 'End')
                    [void]$reader.ReadLine()
                }
            }
        }
        if (!$readers.Count) { return }
        Write-Host 'Ctrl+C stops watching only. Run again after a service restart.'
        while ($true) {
            foreach ($key in $readers.Keys) {
                for ($i = 0; $i -lt 100; $i++) {
                    $line = $readers[$key].ReadLine()
                    if ($null -eq $line) { break }
                    Write-Output "[$key] $line"
                }
            }
            Start-Sleep -Milliseconds 300
        }
    } finally {
        foreach ($reader in $readers.Values) { $reader.Dispose() }
    }
}

function Test-F5Port {
    $client = [Net.Sockets.TcpClient]::new()
    try {
        $request = $client.BeginConnect('127.0.0.1', 9880, $null, $null)
        return ($request.AsyncWaitHandle.WaitOne(500) -and $client.Connected)
    } finally { $client.Dispose() }
}

function Get-ProjectProcesses {
    # The venv launcher remains alive while its system Python child runs.
    $running = @{}
    foreach ($proc in Get-CimInstance Win32_Process -Filter "Name='python.exe'") {
        if ($proc.ExecutablePath -notin @($botPython, $ttsPython)) { continue }
        if ($proc.CommandLine -match '(?:^|[\\/\s"])tts_server\.py"?(?:\s|$)') {
            $running.f5 = $proc.ProcessId
        } elseif ($proc.CommandLine -match '(?:^|[\\/\s"])bot\.py"?(?:\s|$)') {
            if ($proc.CommandLine -match '--(?:profile=community|env=\.env\.community)"?(?:\s|$)') {
                $running.community = $proc.ProcessId
            } elseif ($proc.CommandLine -notmatch '--(?:profile|env)=') {
                $running.main = $proc.ProcessId
            }
        }
    }
    return $running
}

if ($Action -eq 'Logs') { Watch-ServiceLogs; return }
if ($Action -eq 'Console' -and $Service -eq 'all') { throw 'Console requires a single -Service.' }
if ($Action -in 'Background', 'Terminal' -and $Service -in 'main', 'community' -and
    (Test-Path -LiteralPath $ttsPython) -and (Test-Path -LiteralPath "$root\services\tts_server.py")) {
    $names = @('f5', $Service)
}
if (!(Test-Path -LiteralPath $ttsPython)) { $ttsPython = $botPython }
$titles = @{ f5 = 'F5 TTS'; main = 'Discord Bot'; community = 'Community Bot' }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$tabs = @('-w', '0')
$queue = @()

# Serialize launches, including the second check inside each new Terminal tab.
$mutex = [Threading.Mutex]::new($false, ('Local\DiscordGeminiBot-' + ($root -replace '\W', '_')))
$locked = $false
try {
    try { $locked = $mutex.WaitOne(5000) }
    catch [Threading.AbandonedMutexException] { $locked = $true }
    if (!$locked) { throw 'Another launcher is busy. Try again shortly.' }
    $running = Get-ProjectProcesses
    foreach ($name in $names) {
        if ($running[$name]) { Write-Host "[$name] running (PID $($running[$name]))"; continue }
        if ($name -eq 'f5' -and (Test-F5Port)) {
            Write-Warning '[f5] 127.0.0.1:9880 is occupied. Skipping startup.'
            continue
        }
        if ($Action -eq 'Status') { Write-Host "[$name] not detected"; continue }
        $python = $botPython
        $entry = 'bot.py'
        if ($name -eq 'f5') { $python = $ttsPython; $entry = 'services\tts_server.py' }
        if (!(Test-Path -LiteralPath $python)) { throw "Missing $python" }
        if (!(Test-Path -LiteralPath "$root\$entry")) { throw "Missing $entry" }
        if ($name -eq 'community' -and !(Test-Path -LiteralPath "$root\.env.community")) {
            throw 'Missing .env.community. See .env.community.example.'
        }
        $arguments = @('-X', 'utf8', '-u', $entry)
        if ($name -eq 'community') { $arguments += '--profile=community' }
        $queue += [pscustomobject]@{ Name = $name; Python = $python; Arguments = $arguments }
    }
    foreach ($item in $queue) {
        $name = $item.Name
        if ($Action -eq 'Terminal') {
            if ($tabs.Count -gt 2) { $tabs += ';' }
            $tabs += @('new-tab', '-d', $root, '--title', $titles[$name], '--suppressApplicationTitle',
                'powershell.exe', '-NoLogo', '-NoProfile', '-File', $PSCommandPath, '-Action', 'Console', '-Service', $name)
        } elseif ($Action -eq 'Background') {
            $directory = Join-Path $logRoot $stamp
            if ($Preview) { Write-Host "[$name] hidden $($item.Python) $($item.Arguments) -> $directory"; continue }
            [void][IO.Directory]::CreateDirectory($directory)
            $child = Start-Process -FilePath $item.Python -ArgumentList $item.Arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput "$directory\$name.out.log" -RedirectStandardError "$directory\$name.err.log"
            Write-Host "[$name] launched (PID $($child.Id)). Logs in $directory"
        } elseif ($Action -eq 'Console') {
            if ($Preview) { Write-Host "[$name] foreground $($item.Python) $($item.Arguments)"; continue }
            Push-Location -LiteralPath $root
            try {
                $arguments = $item.Arguments
                $process = Start-Process -FilePath $item.Python -ArgumentList $arguments -NoNewWindow -PassThru
                $mutex.ReleaseMutex()
                $locked = $false
                $process.WaitForExit()
                if ($process.ExitCode -ne 0) { [void](Read-Host "Exit $($process.ExitCode). Press Enter to close") }
            } finally { Pop-Location }
        }
    }
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
if ($tabs.Count -gt 2) {
    if ($Preview) { Write-Host "wt.exe $tabs"; return }
    if (!(Get-Command wt.exe -CommandType Application -ErrorAction SilentlyContinue)) {
        throw 'Windows Terminal is unavailable. Run scripts\start_background.bat or use -Action Console -Service main, community or f5.'
    }
    & wt.exe @tabs
    if ($LASTEXITCODE -ne 0) { throw "Windows Terminal exited with code $LASTEXITCODE" }
}
