# Windows PowerShell 5.1. Status is the default so inspecting the project never starts a service.
param(
    [ValidateSet('Status', 'Logs', 'Background', 'Terminal', 'Console', 'Restart', 'Stop')]
    [string]$Action = 'Status',
    [ValidateSet('all', 'main', 'community', 'f5')]
    [string]$Service = 'all',
    [switch]$Preview,
    [switch]$PassThru,
    [switch]$NoAutoF5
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
    $request = $null
    try {
        $request = $client.BeginConnect('127.0.0.1', 9880, $null, $null)
        return ($request.AsyncWaitHandle.WaitOne(150) -and $client.Connected)
    } finally {
        if ($null -ne $request -and $null -ne $request.AsyncWaitHandle) {
            $request.AsyncWaitHandle.Close()
        }
        $client.Dispose()
    }
}

function Get-ListeningPidsOnPort {
    param([int]$Port = 9880)
    $pids = New-Object 'System.Collections.Generic.HashSet[int]'
    $netstat = Join-Path $env:SystemRoot 'System32\netstat.exe'
    foreach ($proto in 'TCP', 'TCPv6') {
        $lines = & $netstat -ano -p $proto 2>$null
        foreach ($line in $lines) {
            $parts = $line.Trim() -split '\s+'
            if ($parts.Count -lt 5 -or $parts[0] -ne 'TCP') { continue }
            $local = $parts[1]
            $remote = $parts[2]
            $state = $parts[3]
            $pidText = $parts[$parts.Count - 1]
            if ($local -notin @("127.0.0.1:$Port", "0.0.0.0:$Port", "[::]:$Port", "[::1]:$Port")) { continue }
            $isListening = ($state -eq 'LISTENING') -or ($remote -in @('0.0.0.0:0', '[::]:0'))
            if (!$isListening) { continue }
            $procId = 0
            if ([int]::TryParse($pidText, [ref]$procId) -and $procId -gt 0) {
                [void]$pids.Add($procId)
            }
        }
    }
    return @($pids)
}

function Get-PythonProcessSnapshot {
    return @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue)
}

function Get-ProjectProcesses {
    param(
        [object[]]$Snapshot,
        [switch]$AllowDuplicates,
        [hashtable]$Duplicates
    )
    # The venv launcher remains alive while its system Python child runs.
    if ($null -eq $Snapshot) { $Snapshot = Get-PythonProcessSnapshot }
    $running = @{}
    foreach ($proc in $Snapshot) {
        if ($proc.ExecutablePath -notin @($botPython, $ttsPython)) { continue }
        if ($proc.CommandLine -match '(?:^|[\\/\s"])tts_server\.py"?(?:\s|$)') {
            $key = 'f5'
        } elseif ($proc.CommandLine -match '(?:^|[\\/\s"])bot\.py"?(?:\s|$)') {
            if ($proc.CommandLine -match '--(?:profile=community|env=\.env\.community)"?(?:\s|$)') {
                $key = 'community'
            } elseif ($proc.CommandLine -notmatch '--(?:profile|env)=') {
                $key = 'main'
            } else { continue }
        } else { continue }
        if ($running.ContainsKey($key)) {
            if ($Action -in 'Restart', 'Stop' -and $key -in $names -and !$AllowDuplicates) {
                throw "[$key] Multiple launchers detected. Resolve duplicates before continuing."
            }
            if ($null -ne $Duplicates) { $Duplicates[$key] = $true }
            if ($AllowDuplicates) { continue }
        }
        $running[$key] = $proc
    }
    return $running
}

function Stop-ProjectLaunchers {
    param([object[]]$Targets, [object[]]$Snapshot)
    if (!$Targets.Count) { return $false }
    $byPid = @{}
    foreach ($proc in $Snapshot) { $byPid[[int]$proc.ProcessId] = $proc }
    $validated = @()
    foreach ($target in $Targets) {
        $name = $target.Name
        $launcher = $target.Launcher
        $processId = [int]$launcher.ProcessId
        if ($Preview) {
            Write-Host "[$name] would stop tree (PID $processId)"
            continue
        }
        # Revalidate each process against the cached snapshot and live PID before
        # targeting its tree. The venv launcher owns the worker subtree.
        $current = $byPid[$processId]
        $live = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if (!$current -or !$live -or
            $current.CreationDate -ne $launcher.CreationDate -or
            $current.ExecutablePath -ne $launcher.ExecutablePath -or
            $current.CommandLine -cne $launcher.CommandLine) {
            throw "[$name] Launcher changed. Check Status and retry."
        }
        $validated += $target
    }
    if ($Preview -or !$validated.Count) { return $false }
    $taskkill = "$env:SystemRoot\System32\taskkill.exe"
    $helpers = @()
    try {
        foreach ($target in $validated) {
            $processId = [int]$target.Launcher.ProcessId
            $helper = Start-Process -FilePath $taskkill -ArgumentList '/PID', $processId, '/T', '/F' -WindowStyle Hidden -PassThru
            try { [void]$helper.Handle } catch {}
            $helpers += [pscustomobject]@{ Name = $target.Name; ProcessId = $processId; Helper = $helper }
        }
        $deadline = [DateTime]::UtcNow.AddSeconds(10)
        foreach ($entry in $helpers) {
            $remainingMs = [int][Math]::Max(0, ($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            if (!$entry.Helper.WaitForExit($remainingMs)) {
                try { $entry.Helper.Kill() } catch {}
                throw "[$($entry.Name)] Timed out stopping PID $($entry.ProcessId)."
            }
            if ($null -ne $entry.Helper.ExitCode -and $entry.Helper.ExitCode -ne 0 -and
                (Get-Process -Id $entry.ProcessId -ErrorAction SilentlyContinue)) {
                throw "[$($entry.Name)] Could not stop PID $($entry.ProcessId)."
            }
        }
        while ($true) {
            $alive = @()
            foreach ($entry in $helpers) {
                if (Get-Process -Id $entry.ProcessId -ErrorAction SilentlyContinue) { $alive += $entry }
            }
            if (!$alive.Count) { break }
            if ([DateTime]::UtcNow -ge $deadline) {
                $first = $alive[0]
                throw "[$($first.Name)] PID $($first.ProcessId) is still running."
            }
            Start-Sleep -Milliseconds 50
        }
        foreach ($entry in $helpers) {
            Write-Host "[$($entry.Name)] stopped (PID $($entry.ProcessId))"
        }
    } finally {
        foreach ($entry in $helpers) {
            if ($null -ne $entry.Helper) { $entry.Helper.Dispose() }
        }
    }
    return $true
}

if ($Action -eq 'Logs') { Watch-ServiceLogs; return }
if ($Action -eq 'Console' -and $Service -eq 'all') { throw 'Console requires a single -Service.' }
if (!$NoAutoF5 -and $Action -in 'Background', 'Terminal' -and $Service -in 'main', 'community' -and
    (Test-Path -LiteralPath $ttsPython) -and (Test-Path -LiteralPath "$root\services\tts_server.py")) {
    $names = @('f5', $Service)
}
$hasTts = Test-Path -LiteralPath $ttsPython
if (!$hasTts) { $ttsPython = $botPython }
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
    $snapshot = Get-PythonProcessSnapshot
    $duplicates = @{}
    $allowDuplicates = ($Action -eq 'Status' -and $PassThru)
    $running = Get-ProjectProcesses -Snapshot $snapshot -AllowDuplicates:$allowDuplicates -Duplicates $duplicates
    foreach ($name in $names) {
        if ($Action -eq 'Status' -and $PassThru) {
            $state = if ($duplicates[$name]) { 'duplicate' }
                elseif ($running[$name]) { 'running' }
                elseif ($name -eq 'f5' -and (Test-F5Port)) { 'occupied' }
                elseif ($name -eq 'f5' -and !$hasTts) { 'optional' }
                elseif ($name -ne 'f5' -and !(Test-Path -LiteralPath $botPython)) { 'install' }
                elseif ($name -eq 'main' -and !(Test-Path -LiteralPath "$root\.env")) { 'configure' }
                elseif ($name -eq 'community' -and !(Test-Path -LiteralPath "$root\.env.community")) { 'configure' }
                else { 'stopped' }
            [pscustomobject]@{ Name = $name; State = $state }
            continue
        }
        if ($Action -eq 'Stop' -and !$running[$name]) { continue }
        if ($running[$name] -and $Action -notin 'Restart', 'Stop') {
            Write-Host "[$name] running (PID $($running[$name].ProcessId))"
            continue
        }
        if ($name -eq 'f5' -and !$running[$name] -and (Test-F5Port)) {
            if ($Action -eq 'Restart') { throw '[f5] Port 9880 is occupied by an unmanaged process.' }
            Write-Warning '[f5] 127.0.0.1:9880 is occupied. Skipping startup.'
            continue
        }
        if ($Action -eq 'Status') { Write-Host "[$name] not detected"; continue }
        $python = $botPython
        $entry = 'bot.py'
        if ($name -eq 'f5') { $python = $ttsPython; $entry = 'services\tts_server.py' }
        if ($Action -ne 'Stop') {
            if (!(Test-Path -LiteralPath $python)) { throw "Missing $python" }
            if (!(Test-Path -LiteralPath "$root\$entry")) { throw "Missing $entry" }
            if ($name -eq 'community' -and !(Test-Path -LiteralPath "$root\.env.community")) {
                throw 'Missing .env.community. See .env.community.example.'
            }
        }
        $arguments = @('-X', 'utf8', '-u', $entry)
        if ($name -eq 'community') { $arguments += '--profile=community' }
        if ($Action -in 'Restart', 'Stop' -and $running[$name]) {
            # Discovery also sees manually started scripts. Only stop an exact
            # launcher invocation, never a different program mentioning bot.py.
            $expected = '^"?' + [regex]::Escape($python) + '"?\s+' +
                [regex]::Escape(($arguments -join ' ')) + '\s*$'
            if ($running[$name].ExecutablePath -ne $python -or $running[$name].CommandLine -notmatch $expected) {
                throw "[$name] Unrecognized launch command. Stop it manually before restarting."
            }
        }
        $queue += [pscustomobject]@{ Name = $name; Python = $python; Arguments = $arguments }
    }
    if ($Action -in 'Restart', 'Stop') {
        # Validate the entire plan before interrupting any service.
        if ('f5' -in $names -and $running.f5 -and (Test-F5Port)) {
            $launcherId = $running.f5.ProcessId
            $allowed = @($launcherId) + @($snapshot | Where-Object { $_.ParentProcessId -eq $launcherId } |
                Select-Object -ExpandProperty ProcessId)
            $listenerPids = Get-ListeningPidsOnPort -Port 9880
            foreach ($listenerPid in $listenerPids) {
                if ($listenerPid -notin $allowed) {
                    throw '[f5] Port 9880 belongs to another process. No services stopped.'
                }
            }
        }
        if (!$Preview -and $Action -eq 'Restart') { [void][IO.Directory]::CreateDirectory((Join-Path $logRoot $stamp)) }
        $stopTargets = @()
        foreach ($name in 'main', 'community', 'f5') {
            if ($name -in $names -and $running[$name]) {
                $stopTargets += [pscustomobject]@{ Name = $name; Launcher = $running[$name] }
            }
        }
        $didStop = Stop-ProjectLaunchers -Targets $stopTargets -Snapshot $snapshot
        if ($Action -eq 'Stop') { return }
        if (!$Preview) {
            if ($didStop) {
                $remaining = Get-ProjectProcesses
                foreach ($name in $names) {
                    if ($remaining[$name]) { throw "[$name] Another launcher is running. Check Status." }
                }
            }
            if ('f5' -in $names -and $running.f5) {
                $deadline = [DateTime]::UtcNow.AddSeconds(10)
                while (Test-F5Port) {
                    if ([DateTime]::UtcNow -ge $deadline) { throw '[f5] Port 9880 did not become available.' }
                    Start-Sleep -Milliseconds 100
                }
            }
        }
    }
    foreach ($item in $queue) {
        $name = $item.Name
        if ($Action -eq 'Terminal') {
            if ($tabs.Count -gt 2) { $tabs += ';' }
            $tabs += @('new-tab', '-d', $root, '--title', $titles[$name], '--suppressApplicationTitle',
                'powershell.exe', '-NoLogo', '-NoProfile', '-File', $PSCommandPath, '-Action', 'Console', '-Service', $name)
        } elseif ($Action -in 'Background', 'Restart') {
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
