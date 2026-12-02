param([Parameter(Mandatory)][string]$Stage, [Parameter(Mandatory)][int]$ParentPid)
$ErrorActionPreference = 'Stop'
# 此脚本从当前版本复制到独立暂存目录运行；被替换的 Qt DLL 和 EXE 在旧进程退出后才可移动。
$root = Split-Path -LiteralPath $Stage
$plan = Get-Content -LiteralPath (Join-Path $Stage 'plan.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$before = Join-Path $Stage 'previous'
$next = Join-Path $Stage 'next'
$receipt = Join-Path $Stage 'started'
$old = [Collections.Generic.List[string]]::new()
$added = [Collections.Generic.List[string]]::new()
$rootLock = $null
$child = $null
$closed = $false
function Move-Entry([string]$From, [string]$To) {
    if ([IO.Directory]::Exists($From)) { [IO.Directory]::Move($From, $To) }
    else { [IO.File]::Move($From, $To) }
}
function Start-Workbench([bool]$NewVersion) {
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = Join-Path $root '砰砰解析台.exe'
    $info.WorkingDirectory = $root
    $info.Arguments = $plan.arguments
    $info.UseShellExecute = $false
    $info.EnvironmentVariables['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    if ($NewVersion) { $info.EnvironmentVariables['PENGPENG_UPDATE_RECEIPT'] = $receipt }
    else { $info.EnvironmentVariables.Remove('PENGPENG_UPDATE_RECEIPT') }
    return [Diagnostics.Process]::Start($info)
}
try {
    # 不同 workspace 可能打开同一套程序；同一时刻只有一个助手能取得安装锁。
    $rootLock = [IO.FileStream]::new((Join-Path $root '.pengpeng-update.lock'), [IO.FileMode]::OpenOrCreate,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None, 4096, [IO.FileOptions]::DeleteOnClose)
    $parent = Get-Process -Id $ParentPid -ErrorAction SilentlyContinue
    [IO.File]::WriteAllText((Join-Path $Stage 'waiting'), 'ready')
    if ($parent -and !$parent.WaitForExit(90000)) { throw '原程序尚未退出，已停止替换。' }
    $closed = $true
    if ((Get-Content -LiteralPath (Join-Path $root 'VERSION.txt') -Encoding UTF8 -TotalCount 1) -ne "砰砰解析台 $($plan.base)") {
        throw '准备补丁后安装版本已改变，请重新检查。'
    }
    [IO.Directory]::CreateDirectory($before) | Out-Null
    foreach ($name in $plan.managed) {
        $installed = Join-Path $root $name
        if (Test-Path -LiteralPath $installed) {
            Move-Entry $installed (Join-Path $before $name)
            $old.Add($name)
        }
        $replacement = Join-Path $next $name
        if (Test-Path -LiteralPath $replacement) {
            Move-Entry $replacement $installed
            $added.Add($name)
        }
    }
    $child = Start-Workbench $true
    $deadline = [DateTime]::UtcNow.AddSeconds(90)
    while (!(Test-Path -LiteralPath $receipt)) {
        if ($child.HasExited) { throw '新版在打开主窗口前退出，正在恢复旧版。' }
        if ([DateTime]::UtcNow -ge $deadline) { throw '新版尚未确认启动。请退出程序并检查日志及 previous 备份。' }
        Start-Sleep -Milliseconds 150
    }
    Remove-Item -LiteralPath (Join-Path $Stage 'plan.json') -ErrorAction SilentlyContinue
} catch {
    $details = $_.Exception.Message
    $outcome = '原程序仍在运行，未替换程序文件。'
    try {
        if (!$child -or $child.HasExited) {
            for ($i = $added.Count-1; $i -ge 0; $i--) {
                Move-Entry (Join-Path $root $added[$i]) (Join-Path $next $added[$i])
            }
            for ($i = $old.Count-1; $i -ge 0; $i--) {
                Move-Entry (Join-Path $before $old[$i]) (Join-Path $root $old[$i])
            }
            if ($closed) {
                $null = Start-Workbench $false
                $outcome = '已恢复原有程序并重新启动；用户工作区未被替换。'
            }
        } else {
            $outcome = '新版进程仍在运行，尚未回退。请先关闭程序，再按发行说明使用 previous 备份或在新目录解压完整包。'
        }
    } catch {
        $details += "`n恢复时遇到：" + $_.Exception.Message
        $outcome = '未能恢复并启动原版。请保留备份和 workspace，在新目录解压正式完整包。'
    }
    $log = Join-Path $Stage 'update-error.txt'
    [IO.File]::WriteAllText($log, "$details`n$outcome")
    if ($rootLock) { $rootLock.Dispose(); $rootLock = $null }
    # 窗口已经退出时没有网页可展示错误；使用系统提示，而不是让用户猜为何仍是旧版。
    # 尚未握手时旧版仍在，错误由原窗口展示。隔离的命令行验收以日志为准。
    if ((Test-Path -LiteralPath (Join-Path $Stage 'waiting')) -and $env:PENGPENG_UPDATE_QA_NO_DIALOG -ne '1') {
        Add-Type -AssemblyName System.Windows.Forms
        [void][Windows.Forms.MessageBox]::Show("$outcome`n`n$details`n`n日志：$log", '砰砰解析台 · 更新未完成',
            [Windows.Forms.MessageBoxButtons]::OK, [Windows.Forms.MessageBoxIcon]::Warning)
    }
    exit 1
} finally { if ($rootLock) { $rootLock.Dispose() } }
