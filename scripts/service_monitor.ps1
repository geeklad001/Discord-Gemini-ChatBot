# Read only the selected background logs. Never send input to the workers.
$monitor = @{ Window=$null; Readers=@{}; Buffer=[char[]]::new(8192); DirStamp='' }

function Get-LogDirStamp {
    $parts = foreach ($base in 'data\service-logs','data\releases') {
        $dir = Join-Path $root $base
        if ([IO.Directory]::Exists($dir)) {
            "$base=" + [IO.Directory]::GetLastWriteTimeUtc($dir).Ticks
        } else {
            "$base=missing"
        }
    }
    return ($parts -join ';')
}

function Close-LogReaders {
    foreach ($source in $monitor.Readers.Values) { $source.Reader.Dispose() }
    $monitor.Readers.Clear()
}

function Find-PanelLogs {
    $folders = foreach ($base in 'data\service-logs','data\releases') {
        $dir = Join-Path $root $base
        if ([IO.Directory]::Exists($dir)) { Get-ChildItem -LiteralPath $dir -Directory }
    }
    $folders = @($folders | Sort-Object CreationTimeUtc -Descending)
    $target = $monitor.Picker.SelectedItem.Tag
    foreach ($service in 'main','community','f5') {
        if ($target -ne 'all' -and $target -ne $service) { continue }
        $latest = $null
        foreach ($dir in $folders) {
            if ([IO.File]::Exists("$($dir.FullName)\$service.out.log") -or
                [IO.File]::Exists("$($dir.FullName)\$service.err.log")) {
                $latest = $dir.FullName
                break
            }
        }
        foreach ($kind in 'out','err') {
            $key = "$service.$kind"
            $path = "$latest\$key.log"
            $source = $monitor.Readers[$key]
            if ($source) {
                $stream = $source.Reader.BaseStream
                if ($latest -and $path -eq $source.Path -and $stream.Length -ge $stream.Position -and [IO.File]::Exists($path)) {
                    continue
                }
                $source.Reader.Dispose()
                $monitor.Readers.Remove($key)
            }
            if (!$latest -or ![IO.File]::Exists($path)) { continue }
            $file = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite, Delete')
            $reader = [IO.StreamReader]::new($file, [Text.Encoding]::UTF8)
            $monitor.Readers[$key] = @{Reader=$reader; Path=$path}
            if ($file.Length -gt 8192) {
                [void]$file.Seek(-8192, 'End')
                [void]$reader.ReadLine()
            }
        }
    }
}

function Update-LogMonitor {
    if (!$monitor.Window -or $monitor.Pause.IsChecked) { return }
    try {
        if ([DateTime]::Now -ge $monitor.Rescan) {
            $force = ($monitor.Rescan -eq [DateTime]::MinValue)
            $stamp = Get-LogDirStamp
            $readersOk = $monitor.Readers.Count -gt 0
            if ($readersOk) {
                foreach ($source in $monitor.Readers.Values) {
                    $stream = $source.Reader.BaseStream
                    if ($stream.Length -lt $stream.Position -or ![IO.File]::Exists($source.Path)) {
                        $readersOk = $false
                        break
                    }
                }
            }
            if ($force -or $stamp -ne $monitor.DirStamp -or !$readersOk) {
                Find-PanelLogs
                $monitor.DirStamp = $stamp
            }
            $monitor.Rescan = [DateTime]::Now.AddSeconds(3)
        }
        $box = $monitor.Box
        $batch = [Text.StringBuilder]::new()
        foreach ($key in @($monitor.Readers.Keys | Sort-Object)) {
            $reader = $monitor.Readers[$key].Reader
            $count = $reader.ReadBlock($monitor.Buffer, 0, $monitor.Buffer.Length)
            if (!$count) { continue }
            $service, $kind = $key.Split('.')
            $channel = if ($kind -eq 'err') { '診斷 stderr' } else { '輸出 stdout' }
            $text = [string]::new($monitor.Buffer, 0, $count)
            $prefix = "[$($labels[$service]) · $channel] "
            [void]$batch.AppendLine($prefix + ($text.TrimEnd([char[]]"`r`n") -replace '\r\n?|\n', ([Environment]::NewLine + $prefix)))
        }
        if ($batch.Length) {
            $box.AppendText($batch.ToString())
            if ($box.Text.Length -gt 120000) { $box.Text = $box.Text.Substring($box.Text.Length - 90000) }
            if ($monitor.Follow.IsChecked) { $box.ScrollToEnd() }
        }
        $monitor.Info.Text = if (!$monitor.Readers.Count) { '尚未找到背景紀錄。前景啟動的服務請看原本的終端分頁。' }
            elseif (!$box.Text.Length) { '等待新的輸出…' }
            else { '正在查看最近的背景紀錄，服務重啟後會自動切換。' }
    } catch {
        $monitor.Info.Text = '暫時讀不到紀錄，稍後會自動重試。'
        Close-LogReaders
        $monitor.Rescan = [DateTime]::Now.AddSeconds(3)
    }
}

function New-LogMonitor {
    $monitor.Window = [Windows.Markup.XamlReader]::Parse(@'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        Title="即時監控 · Discord Bot" Width="850" Height="510" MinHeight="320" MinWidth="660"
        WindowStartupLocation="CenterOwner" Background="#F3F5FA" Foreground="#192443"
        FontFamily="Microsoft JhengHei UI" FontSize="14">
  <DockPanel Margin="18">
    <StackPanel DockPanel.Dock="Top" Orientation="Horizontal" Margin="0,0,0,14">
      <TextBlock Text="即時監控" FontWeight="Bold" FontSize="20" VerticalAlignment="Center"/>
      <ComboBox Name="Picker" Width="155" Margin="20,0" Padding="8,6" SelectedIndex="0" AutomationProperties.Name="選擇服務">
        <ComboBoxItem Tag="all">全部服務</ComboBoxItem>
        <ComboBoxItem Tag="main">主 Bot</ComboBoxItem>
        <ComboBoxItem Tag="community">社群 Bot</ComboBoxItem>
        <ComboBoxItem Tag="f5">F5 語音</ComboBoxItem>
      </ComboBox>
      <CheckBox Name="Follow" IsChecked="True" VerticalAlignment="Center" Content="自動捲動" Margin="0,0,18,0"/>
      <CheckBox Name="Pause" VerticalAlignment="Center" Content="暫停更新" Margin="0,0,18,0"/>
      <Button Name="Clear" Content="清空畫面" Padding="10,5"/>
    </StackPanel>
    <TextBlock DockPanel.Dock="Bottom" Margin="0,9,0,0" Foreground="#556586" Text="紀錄可能含有私人訊息，分享畫面前請留意。關閉監控不會停止服務。"/>
    <TextBlock DockPanel.Dock="Bottom" Name="Info" Margin="0,12,0,0"/>
    <Border Background="#121C31" CornerRadius="9" Padding="12">
      <TextBox Name="Box" IsReadOnly="True" Background="Transparent" Foreground="#DCE9FF"
               BorderThickness="0" FontFamily="Consolas, Microsoft JhengHei UI" TextWrapping="Wrap"
               VerticalScrollBarVisibility="Auto" AutomationProperties.Name="服務輸出"/>
    </Border>
  </DockPanel>
</Window>
'@)
    $monitor.Window.Resources = $window.Resources
    foreach ($key in 'Picker','Box','Follow','Pause','Info') { $monitor[$key] = $monitor.Window.FindName($key) }
    $monitor.Window.FindName('Clear').Add_Click({ $monitor.Box.Clear() })
    $monitor.Follow.Add_Checked({ $monitor.Box.ScrollToEnd() })
    $monitor.Pause.Add_Checked({ $monitor.Info.Text = '已暫停更新，服務仍會繼續執行。' })
    $monitor.Picker.Add_SelectionChanged({
        Close-LogReaders
        $monitor.Box.Clear()
        $monitor.Rescan = [DateTime]::MinValue
        Update-LogMonitor
    })
    $monitor.Rescan = [DateTime]::MinValue
    $monitor.DirStamp = ''
    $monitor.Timer = [Windows.Threading.DispatcherTimer]::new()
    $monitor.Timer.Interval = [TimeSpan]::FromMilliseconds(600)
    $monitor.Timer.Add_Tick({ Update-LogMonitor })
    $monitor.Window.Add_Closed({
        $monitor.Timer.Stop()
        Close-LogReaders
        $monitor.Window = $null
        $monitor.Timer = $null
        $monitor.DirStamp = ''
        foreach ($key in 'Picker','Box','Follow','Pause','Info') { $monitor.Remove($key) }
    })
}

function Show-LogMonitor {
    if ($monitor.Window) {
        $monitor.Window.WindowState = 'Normal'
        [void]$monitor.Window.Activate()
        return
    }
    New-LogMonitor
    $monitor.Window.Owner = $window
    $monitor.Window.Show()
    $monitor.Timer.Start()
    Update-LogMonitor
}
