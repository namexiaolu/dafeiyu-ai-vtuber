param([switch]$DryRun, [switch]$KeepWebUI)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

$root = Split-Path -Parent $PSScriptRoot
$projectPython = Join-Path $root '.venv\Scripts\python.exe'
$failures = @()

function Close-DesktopApp([string]$label, [string[]]$names) {
    $running = @(Get-Process -Name $names -ErrorAction SilentlyContinue)
    if (-not $running.Count) {
        Write-Host "[已退出] $label"
        return $true
    }
    if ($DryRun) {
        Write-Host "[预演] 请求 $label 退出并等待确认"
        return $true
    }

    Write-Host "[退出] $label。若出现确认提示，请在程序窗口确认。"
    foreach ($process in $running) {
        if ($process.MainWindowHandle) {
            try {
                [void]$process.CloseMainWindow()
            } catch {
                Write-Warning "无法向 $label 发送退出请求，请从程序窗口退出。"
            }
        }
    }
    Write-Host "若 $label 缩到系统托盘，请从托盘菜单退出。"
    $deadline = [Diagnostics.Stopwatch]::StartNew()
    do {
        if (-not (Get-Process -Name $names -ErrorAction SilentlyContinue)) {
            Write-Host "[已退出] $label"
            return $true
        }
        Start-Sleep -Milliseconds 400
    } while ($deadline.Elapsed.TotalSeconds -lt 35)
    Write-Warning "$label 仍在运行。请退出该程序后再运行一次下播脚本。"
    return $false
}

function Stop-ProjectPython([string]$label, [string]$entry) {
    $pattern = '(?:^|\s)"?' + [regex]::Escape($entry) + '"?\s*$'
    $matching = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { ($_.CommandLine -replace '/', '\') -match $pattern })
    $parents = @($matching | Where-Object ExecutablePath -eq $projectPython)
    $children = @($matching | Where-Object ParentProcessId -in $parents.ProcessId)
    if (-not $parents.Count) {
        Write-Host "[已停止] $label（无本项目进程）"
        return
    }
    $targets = $children + $parents
    $processIds = ($targets | ForEach-Object ProcessId) -join ', '
    if ($DryRun) {
        Write-Host "[预演] 停止 $label，进程 $processIds"
        return
    }

    foreach ($target in $targets) {
        $current = Get-CimInstance Win32_Process -Filter "ProcessId=$($target.ProcessId)"
        if ($current -and $current.CreationDate -eq $target.CreationDate) {
            Stop-Process -Id $target.ProcessId -ErrorAction Stop
        }
    }
    Write-Host "[已停止] $label，进程 $processIds"
}

if ($DryRun) { Write-Host '预演模式，当前程序继续运行。' }
if (-not (Close-DesktopApp '抖音直播伴侣' @('直播伴侣', '直播伴侣 Launcher'))) { exit 1 }
if (-not (Close-DesktopApp 'OBS Studio' @('obs64'))) { exit 1 }

$services = [ordered]@{
    '主播主程序' = 'main.py'
    'WebUI 管理后台' = 'webui.py'
    '字幕服务' = 'tools\caption_printer.py'
    '口型服务' = 'tools\songroom_lipsync.py'
}
foreach ($label in $services.Keys) {
    if ($KeepWebUI -and $services[$label] -eq 'webui.py') { continue }
    try {
        Stop-ProjectPython $label $services[$label]
    } catch {
        Write-Warning "$label 停止失败。$($_.Exception.Message)"
        $failures += $label
    }
}

if ($failures.Count) { exit 1 }
if ($DryRun) { Write-Host '预演完成。' } else { Write-Host '下播清理完成。' }
