$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework
$launcher = Join-Path $PSScriptRoot 'services.ps1'
$root = Split-Path -Parent $PSScriptRoot
$labels = @{main='主 Bot'; community='社群 Bot'; f5='F5 語音'; all='全部服務'}
$helpText = @{main='一般安裝請選這個'; community='有設定第二個 Bot 時使用'; f5='本機語音合成，使用 Edge 可略過'}
$icons = @{
    main='M12,2 V6 M5,6 H19 Q22,6 22,9 V18 Q22,21 19,21 H5 Q2,21 2,18 V9 Q2,6 5,6 Z M8,11 V13 M16,11 V13 M9,17 H15'
    community='M2,3 H16 V14 H8 L4,18 V14 H2 Z M20,8 H22 V19 H20 V22 L16,19 H10 M6,8 H12'
    f5='M2,10 V14 M7,6 V18 M12,2 V22 M17,6 V18 M22,10 V14'
}
$window = [Windows.Markup.XamlReader]::Parse(@'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    Title="Discord Bot 控制台" Width="712" SizeToContent="Height" ResizeMode="CanMinimize"
    WindowStartupLocation="CenterScreen" Background="#F3F5FA" Foreground="#192443"
    FontFamily="Microsoft JhengHei UI" FontSize="14" UseLayoutRounding="True">
  <Window.Resources>
    <Style TargetType="Button">
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="Background" Value="#EBEEFF"/>
      <Setter Property="Foreground" Value="#3F48B6"/>
      <Setter Property="FontWeight" Value="SemiBold"/>
      <Setter Property="Padding" Value="16,9"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border Name="Surface" CornerRadius="7" Background="{TemplateBinding Background}" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True"><Setter TargetName="Surface" Property="Opacity" Value="0.76"/></Trigger>
              <Trigger Property="IsPressed" Value="True"><Setter TargetName="Surface" Property="Opacity" Value="0.55"/></Trigger>
              <Trigger Property="IsKeyboardFocused" Value="True"><Setter TargetName="Surface" Property="BorderThickness" Value="1"/><Setter TargetName="Surface" Property="BorderBrush" Value="#7A88EC"/></Trigger>
              <Trigger Property="IsEnabled" Value="False"><Setter TargetName="Surface" Property="Opacity" Value="0.45"/></Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>
  </Window.Resources>
  <StackPanel Margin="26,24">
    <DockPanel Margin="0,0,0,20">
      <Button Name="Studio" DockPanel.Dock="Right" VerticalAlignment="Center" Content="聲線中心" Margin="10,0,0,0"/>
      <Button Name="All" DockPanel.Dock="Right" VerticalAlignment="Center" Background="#4854CD" Foreground="White" Content="全部重啟" IsEnabled="False"/>
      <StackPanel>
        <TextBlock Text="Discord Bot 控制台" FontSize="25" FontWeight="Bold"/>
        <TextBlock Margin="0,7,0,0" Foreground="#526180" Text="關閉控制台後，已啟動的服務會繼續執行。"/>
      </StackPanel>
    </DockPanel>
    <StackPanel Name="Rows"/>
    <TextBlock Name="Notice" Margin="2,4,2,12" TextWrapping="Wrap" MinHeight="38" Foreground="#445477" Text="正在查看這台電腦的服務…"/>
    <DockPanel>
      <Button DockPanel.Dock="Right" Name="Refresh" Content="更新狀態" Background="White"/>
      <Button DockPanel.Dock="Right" Name="Logs" Content="開啟紀錄資料夾" Margin="0,0,10,0" Background="White"/>
      <Button DockPanel.Dock="Right" Name="Monitor" Content="即時監控" Margin="0,0,10,0" Background="#4854CD" Foreground="White"/>
      <TextBlock Name="Updated" Foreground="#5C6C87" VerticalAlignment="Center"/>
    </DockPanel>
  </StackPanel>
</Window>
'@)
$rowTemplate = @'
<Border xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" CornerRadius="12" Background="White" Padding="18,17" Margin="0,0,0,12">
  <Grid>
    <Grid.ColumnDefinitions>
      <ColumnDefinition Width="58"/><ColumnDefinition Width="*"/><ColumnDefinition Width="112"/><ColumnDefinition Width="166"/>
    </Grid.ColumnDefinitions>
    <Border Width="42" Height="42" HorizontalAlignment="Left" Background="#EDF0FF" CornerRadius="11">
      <Path Stroke="#4854CD" StrokeThickness="1.9" StrokeLineJoin="Round" StrokeStartLineCap="Round" StrokeEndLineCap="Round"
        Data="ICON" Width="24" Height="24" Stretch="Uniform"/>
    </Border>
    <StackPanel Grid.Column="1" VerticalAlignment="Center">
      <TextBlock Text="LABEL" FontWeight="Bold" FontSize="17"/>
      <TextBlock Name="Hint" FontSize="13" Foreground="#5B6782" Margin="0,5,0,0" Text="HELP"/>
    </StackPanel>
    <TextBlock Name="State" Grid.Column="2" VerticalAlignment="Center" FontWeight="SemiBold" Text="確認中"/>
    <StackPanel Grid.Column="3" Orientation="Horizontal" HorizontalAlignment="Right" VerticalAlignment="Center">
      <Button Name="Start" Content="啟動" MinWidth="78" IsEnabled="False"/>
      <Button Name="Stop" Content="停止" Margin="8,0,0,0" Foreground="#A53649" Background="#FFF0F1" Visibility="Collapsed"/>
    </StackPanel>
  </Grid>
</Border>
'@
$rows = @{}
$allButton = $window.FindName('All')
$notice = $window.FindName('Notice')
$refresh = $window.FindName('Refresh')
$updated = $window.FindName('Updated')
$state = @{ Job=$null; Pending=$null; PendingRetries=0; QueuedAction=$null; Next=[DateTime]::Now; Confirming=$false; Initialized=$false }
$states = @{
    running='●  執行中'; stopped='○  已停止'; occupied='連接埠佔用'
    duplicate='偵測到重複程序'; optional='未安裝'; install='待安裝'; configure='未設定'
}

function Set-PanelStatus($Items) {
    $ready = $true
    $active = 0
    foreach ($entry in $Items) {
        $row = $rows[$entry.Name]
        $running = $entry.State -eq 'running'
        $row.State.Text = $states[$entry.State]
        $row.State.Foreground = if ($running) { '#087758' } else { '#626E85' }
        $row.Hint.Text = switch ($entry.State) {
            'install' { '請先完成新手教學的套件安裝' }
            'configure' { if ($entry.Name -eq 'main') { '請先完成新手教學的金鑰設定' } else { '沒有第二個 Bot 可略過' } }
            'occupied' { '其他程式正在使用 9880' }
            'duplicate' { '請先關閉重複的啟動視窗後再重啟' }
            default { $helpText[$entry.Name] }
        }
        $row.Start.IsEnabled = $entry.State -in 'running', 'stopped'
        $row.Start.Content = if ($running) { '重啟' } else { '啟動' }
        $row.Stop.Visibility = if ($running) { 'Visible' } else { 'Collapsed' }
        if ($running) { $active++ }
        if (!$row.Start.IsEnabled) { $ready = $false }
    }
    $allButton.Visibility = if ($ready) { 'Visible' } else { 'Collapsed' }
    $allButton.Content = if ($active) { '全部重啟' } else { '全部啟動' }
    $allButton.IsEnabled = $ready
    $updated.Text = '上次更新  ' + (Get-Date -Format 'HH:mm:ss')
}

function Get-ActionProgressText($Action, $Target) {
    if ($Action -eq 'Restart') {
        switch ($Target) {
            'f5' { return '正在重啟 F5 語音（背景載入模型約需 20～30 秒）…' }
            'all' { return '正在重啟全部服務，請稍候…' }
            default { return "正在重啟$($labels[$Target])，請稍候…" }
        }
    }
    return "正在處理$($labels[$Target])，請稍候…"
}

# Keep process queries and shutdown waits off the WPF dispatcher.
function Start-PanelJob($Action, $Target) {
    if ($state.Job) { return }
    $ps = [PowerShell]::Create()
    [void]$ps.AddCommand($launcher).AddParameter('Action', $Action).AddParameter('Service', $Target)
    if ($Action -eq 'Status') { [void]$ps.AddParameter('PassThru') }
    if ($Action -eq 'Background') { [void]$ps.AddParameter('NoAutoF5') }
    $state.Job = @{Shell=$ps; Handle=$ps.BeginInvoke(); Action=$Action; Target=$Target; Cancelled=$false}
    $refresh.IsEnabled = $false
    if ($Action -ne 'Status') {
        $window.FindName('Rows').IsEnabled = $false
        $allButton.IsEnabled = $false
        $notice.Text = Get-ActionProgressText $Action $Target
    }
}

function Invoke-PanelAction($Target, $Action) {
    if (($state.Job -and $state.Job.Action -ne 'Status') -or $state.QueuedAction) { return }
    $state.Confirming = $true
    try {
        if ($Action -ne 'Background') {
            $verb = if ($Action -eq 'Stop') { '停止' } else { '重啟' }
            $impact = switch ($Target) {
                'all' { '兩個 Bot 會暫時離線，語音會中斷。已停止的服務也會啟動。' }
                'f5' { '正在合成的語音會中斷，兩個 Bot 會維持原狀。' }
                default { '這個 Bot 會離開語音頻道，正在處理的工作也會中斷。' }
            }
            $answer = [Windows.MessageBox]::Show($window, "確定要$verb$($labels[$Target])嗎？" + [Environment]::NewLine + $impact,
                '確認操作', 'YesNo', 'Warning', 'No')
            if ($answer -ne 'Yes') { return }
        }
        if ($state.Job) {
            $state.QueuedAction = @{ Action = $Action; Target = $Target }
            $state.Job.Cancelled = $true
            $window.FindName('Rows').IsEnabled = $false
            $allButton.IsEnabled = $false
            $refresh.IsEnabled = $false
            $notice.Text = Get-ActionProgressText $Action $Target
            [void]$state.Job.Shell.BeginStop($null, $null)
            return
        }
        Start-PanelJob $Action $Target
    } finally { $state.Confirming = $false }
}

foreach ($key in 'main','community','f5') {
    $card = [Windows.Markup.XamlReader]::Parse($rowTemplate.Replace('ICON',$icons[$key]).Replace('LABEL',$labels[$key]).Replace('HELP',$helpText[$key]))
    [void]$window.FindName('Rows').Children.Add($card)
    $row = @{}
    foreach ($part in 'Start','Stop','State','Hint') { $row[$part] = $card.FindName($part) }
    $rows[$key] = $row
    $row.Start.Tag = $key
    $row.Stop.Tag = $key
    $row.Start.Add_Click({ Invoke-PanelAction $this.Tag $(if ($this.Content -eq '啟動') { 'Background' } else { 'Restart' }) })
    $row.Stop.Add_Click({ Invoke-PanelAction $this.Tag 'Stop' })
}
$allButton.Add_Click({ Invoke-PanelAction 'all' $(if ($this.Content -eq '全部啟動') { 'Background' } else { 'Restart' }) })
$refresh.Add_Click({ Start-PanelJob 'Status' 'all' })
. (Join-Path $PSScriptRoot 'service_monitor.ps1')
$window.FindName('Monitor').Add_Click({ Show-LogMonitor })
$window.FindName('Studio').Add_Click({
    $python = Join-Path $root '.venv\Scripts\pythonw.exe'
    try {
        if (!(Test-Path -LiteralPath $python)) { throw 'Missing Python' }
        Start-Process -FilePath $python -WorkingDirectory $root -WindowStyle Hidden -ArgumentList '-X','utf8','-m','services.voice_studio'
        $notice.Text = '正在瀏覽器開啟本機聲線中心。管理頁含有私人設定，請勿分享網址。'
    } catch { $notice.Text = '無法啟動聲線中心，請先依新手教學安裝套件。' }
})
$window.FindName('Logs').Add_Click({
    $folder = Join-Path $root 'data\service-logs'
    if (Test-Path -LiteralPath $folder) { Invoke-Item -LiteralPath $folder }
    else { $notice.Text = '還沒有背景紀錄，第一次啟動後就會建立。' }
})

function Update-Panel {
    if ($state.Confirming) { return }
    $job = $state.Job
    if (!$job) {
        if ($state.QueuedAction) {
            $queued = $state.QueuedAction
            $state.QueuedAction = $null
            Start-PanelJob $queued.Action $queued.Target
            return
        }
        if ([DateTime]::Now -ge $state.Next) { Start-PanelJob 'Status' 'all' }
        return
    }
    if (!$job.Handle.IsCompleted) { return }
    $state.Job = $null
    if ($job.Cancelled -or $state.QueuedAction) {
        try { $job.Shell.Dispose() } catch {}
        $queued = $state.QueuedAction
        $state.QueuedAction = $null
        if ($queued) { Start-PanelJob $queued.Action $queued.Target }
        return
    }
    $state.Next = [DateTime]::Now.AddSeconds(8)
    try {
        $result = $job.Shell.EndInvoke($job.Handle)
        if ($job.Shell.HadErrors) { throw $job.Shell.Streams.Error[0] }
        if ($job.Action -ne 'Status') {
            $state.Pending = $job
            $state.PendingRetries = 0
            $state.Next = [DateTime]::Now.AddMilliseconds(350)
            $notice.Text = '正在確認服務狀態…'
            return
        }
        if ($result.Count -ne 3) { throw 'Status unavailable' }
        Set-PanelStatus $result
        $window.FindName('Rows').IsEnabled = $true
        $refresh.IsEnabled = $true
        if ($state.Pending) {
            $target = $state.Pending.Target
            $expected = if ($state.Pending.Action -eq 'Stop') { 'stopped' } else { 'running' }
            $failed = @($result | Where-Object { ($target -eq 'all' -or $target -eq $_.Name) -and $_.State -ne $expected })
            if ($failed.Count -and $state.PendingRetries -lt 2) {
                $state.PendingRetries++
                $state.Next = [DateTime]::Now.AddMilliseconds(600)
                $notice.Text = '正在確認服務狀態…'
                return
            }
            if ($failed.Count) { $notice.Text = '服務未如預期執行。請查看最新的紀錄，確認設定後再試。' }
            elseif ($expected -eq 'stopped') { $notice.Text = "$($labels[$target])已停止。" }
            else { $notice.Text = "$($labels[$target])程序已啟動。Bot 連線狀態請到 Discord 確認。" }
            $state.Pending = $null
            $state.PendingRetries = 0
        } elseif (!$state.Initialized) {
            $notice.Text = '「執行中」表示程式在這台電腦上運作。請到 Discord 確認 Bot 是否上線。'
        }
        $state.Initialized = $true
    } catch {
        $msg = $_.Exception.Message
        $isFatal = $msg -match 'Unrecognized|Multiple launchers|9880|Missing'
        $notice.Text = switch -Regex ($msg) {
            'Unrecognized|Multiple launchers' { '偵測到其他啟動方式。請先關閉原本的機器人黑色視窗，再更新狀態。'; break }
            '9880' { '語音服務的連接埠被占用。請先確認是否已開啟其他 F5 程式。'; break }
            'Missing' { '找不到必要檔案，請依照新手教學完成設定與安裝。'; break }
            default {
                if ($state.Initialized -and $job.Action -eq 'Status') { '狀態更新暫時逾時，稍後會自動重試。' }
                else { '暫時無法完成操作，請稍後更新狀態並查看紀錄。' }
            }
        }
        $refresh.IsEnabled = $true
        if ($state.Initialized -and $job.Action -eq 'Status' -and !$isFatal) {
            $window.FindName('Rows').IsEnabled = $true
        } else {
            $state.Pending = $null
            $state.PendingRetries = 0
            $allButton.IsEnabled = $false
            $window.FindName('Rows').IsEnabled = $false
        }
        $state.Initialized = $true
        if ($job.Action -ne 'Status') { $state.Next = [DateTime]::Now }
    } finally { $job.Shell.Dispose() }
}
$timer = [Windows.Threading.DispatcherTimer]::new()
$timer.Interval = [TimeSpan]::FromMilliseconds(200)
$timer.Add_Tick({ Update-Panel })
$window.Add_Closing({
    if (($state.Job -and $state.Job.Action -ne 'Status') -or $state.QueuedAction) {
        $_.Cancel = $true
        $notice.Text = '正在處理服務，請等操作結束再關閉。'
    }
})
if ($MyInvocation.InvocationName -ne '.') {
    $timer.Start()
    try { [void]$window.ShowDialog() }
    finally {
        $timer.Stop()
        if ($state.Job) { $state.Job.Shell.Dispose() }
    }
}
