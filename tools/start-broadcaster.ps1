$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root 'out\songroom'
$python = Join-Path $root '.venv\Scripts\python.exe'
$config = Get-Content -LiteralPath (Join-Path $root 'config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$results = [ordered]@{}
$apps = Get-ItemProperty @(
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
    'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
) -ErrorAction SilentlyContinue
[void][IO.Directory]::CreateDirectory($out)

function Invoke-Step($name, [scriptblock]$action) {
    Write-Host "[启动] $name"
    try {
        & $action
        $results[$name] = $true
        Write-Host "[通过] $name"
    } catch {
        $results[$name] = $false
        Write-Host "[失败] $name - $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

function Test-Listening([int]$port) {
    return [bool]([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().
        GetActiveTcpListeners() | Where-Object Port -eq $port | Select-Object -First 1)
}

function Wait-Ready([scriptblock]$check, [string]$failure, [int]$seconds = 25) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        try {
            if (& $check) { return }
        } catch {
            # The process can have a listening socket before its HTTP route is ready.
        }
        Start-Sleep -Milliseconds 350
    } while ($timer.Elapsed.TotalSeconds -lt $seconds)
    throw $failure
}

function Start-LoggedProcess($file, [string[]]$arguments, $logName) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "找不到程序：$file" }
    Start-Process -FilePath $file -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $out "$logName.stdout.txt") `
        -RedirectStandardError (Join-Path $out "$logName.stderr.txt")
}

function Start-PythonService([int]$port, $entry, $logName, [string[]]$extraArguments = @()) {
    if (Test-Listening $port) {
        Write-Host "  端口 $port 已在监听，检查现有服务。"
        return
    }
    Start-LoggedProcess $python (@('-u', '-X', 'utf8', $entry) + $extraArguments) $logName
}

function Start-DesktopApp($displayName, [string[]]$processNames, $defaultPath) {
    if (Get-Process -Name $processNames -ErrorAction SilentlyContinue) {
        Write-Host '  已在运行。'
        return
    }
    $registered = $apps | Where-Object DisplayName -Like "$displayName*" | Select-Object -First 1
    $exe = ([string]$registered.DisplayIcon).Trim('"') -replace ',\s*-?\d+$', ''
    $exe = $exe.Trim('"')
    if (-not $exe -or -not (Test-Path -LiteralPath $exe -PathType Leaf)) { $exe = $defaultPath }
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "找不到 $displayName 的启动程序。" }
    Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)
    Wait-Ready { Get-Process -Name $processNames -ErrorAction SilentlyContinue } "未检测到 $displayName 进程。"
}

Invoke-Step '字幕和口型' {
    foreach ($helper in 'start-caption-printer.ps1', 'start-songroom-lipsync.ps1') {
        & powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot $helper)
        if ($LASTEXITCODE -ne 0) { throw "$helper 启动失败。" }
    }
    Wait-Ready { (Invoke-RestMethod 'http://127.0.0.1:5500/health' -TimeoutSec 2).service -eq 'local-caption-printer' } '字幕服务未就绪。'
    Wait-Ready {
        $savedPid = Get-Content -LiteralPath (Join-Path $out 'lipsync.pid') -ErrorAction Stop
        (Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$savedPid)").CommandLine -like '*songroom_lipsync.py*'
    } '口型服务未就绪。'
}

if ($config.platform -eq 'dydm') {
    Invoke-Step '抖音内置弹幕依赖' {
        if ([string]$config.room_display_id -notmatch '^\s*(https://live\.douyin\.com/)?[0-9]+([/?#]\S*)?\s*$') {
            throw '请填写抖音直播间号或 live.douyin.com 直播间链接。'
        }
        & $python -X utf8 (Join-Path $PSScriptRoot 'dydm_worker.py') --check
        if ($LASTEXITCODE -ne 0) { throw '抖音内置弹幕监听不可用，请检查 Node.js 和程序文件。' }
    }
}

$modelApis = @([string]$config.openai.api) + @(
    @($config.chatgpt.fallback_endpoints) | ForEach-Object { [string]$_.api }
)
if ($modelApis -contains 'http://127.0.0.1:4097/v1') {
    Invoke-Step 'OpenCode' {
        if (-not (Test-Listening 4098)) {
            $openCode = (Get-Command opencode.cmd -ErrorAction Stop).Source
            $previousOpenCodeConfig = $env:OPENCODE_CONFIG_CONTENT
            try {
                $env:OPENCODE_CONFIG_CONTENT = '{"agent":{"live-reply":{"mode":"primary","description":"Live chat text replies","permission":{"*":"deny"}}}}'
                Start-LoggedProcess $openCode @('serve', '--hostname', '127.0.0.1', '--port', '4098') 'opencode'
            } finally {
                $env:OPENCODE_CONFIG_CONTENT = $previousOpenCodeConfig
            }
        }
        Start-PythonService 4097 'tools\opencode_bridge.py' 'opencode-bridge'
        Wait-Ready {
            $bridgeModels = Invoke-RestMethod 'http://127.0.0.1:4097/v1/models' -TimeoutSec 2
            $null -ne $bridgeModels.PSObject.Properties['data']
        } 'OpenCode bridge is unavailable.'
    }
}

Invoke-Step '主播主程序' {
    if ($config.platform -eq 'dydm' -and -not $results['抖音内置弹幕依赖']) {
        throw '弹幕监听尚未就绪，请修复后重试。'
    }
    $apiPort = [int]$config.api_port
    Start-PythonService $apiPort 'main.py' 'main'
    Wait-Ready {
        $queue = Invoke-RestMethod "http://127.0.0.1:$apiPort/song_queue" -TimeoutSec 2
        $null -ne $queue.PSObject.Properties['upcoming']
    } "主播 API 未就绪。日志位于 $out\main.stderr.txt"
    if ($config.live2d.enable) {
        $stageUrl = "http://127.0.0.1:$($config.live2d.port)/Live2D/stage-portrait.html"
        Wait-Ready { (Invoke-WebRequest $stageUrl -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } 'Live2D 竖屏页面未就绪。'
        Write-Host "  OBS 竖屏源：$stageUrl"
    }
}

Invoke-Step 'OBS Studio' {
    Start-DesktopApp 'OBS Studio' @('obs64') (Join-Path $env:ProgramFiles 'obs-studio\bin\64bit\obs64.exe')
}

Invoke-Step '抖音直播伴侣' {
    Start-DesktopApp '直播伴侣' @('直播伴侣','直播伴侣 Launcher') (Join-Path ${env:ProgramFiles(x86)} 'webcast_mate\直播伴侣 Launcher.exe')
}

Invoke-Step 'WebUI 管理后台' {
    $webPort = [int]$config.webui.port
    $webUrl = "http://127.0.0.1:$webPort/"
    Start-PythonService $webPort 'webui.py' 'webui' @('--no-browser')
    Wait-Ready { (Invoke-WebRequest $webUrl -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } "WebUI 未就绪。日志位于 $out\webui.stderr.txt"
    Start-Process $webUrl
    Write-Host "  $webUrl"
}

Invoke-Step '本地大模型' {
    if ($config.chat_type -ne 'chatgpt') { throw '当前聊天类型未使用 OpenAI 兼容接口。' }
    $endpoint = [uri]([string]$config.openai.api)
    if (-not $endpoint.IsAbsoluteUri -or -not $endpoint.IsLoopback -or $endpoint.Scheme -notin @('http', 'https')) {
        throw '请将 OpenAI 兼容接口配置为本机 HTTP 地址。'
    }
    $model = [string]$config.chatgpt.model
    if (-not $model.Trim()) { throw '主播配置没有填写模型名。' }
    $base = $endpoint.AbsoluteUri.TrimEnd('/')
    $headers = @{}
    $key = @($config.openai.api_key)[0]
    if ($key) { $headers.Authorization = "Bearer $key" }
    if ($endpoint.Port -eq 11434 -and -not (Test-Listening $endpoint.Port)) {
        $ollama = Get-Command ollama.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        $ollamaPath = if ($ollama) { $ollama.Source } else { Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe' }
        Start-LoggedProcess $ollamaPath @('serve') 'ollama'
    }
    Wait-Ready {
        $script:modelList = Invoke-RestMethod "$base/models" -Headers $headers -TimeoutSec 2
        $null -ne $modelList.PSObject.Properties['data']
    } "无法读取本地模型列表。请检查 $($endpoint.Authority) 和 Ollama 服务。"
    if ($model -cnotin @($modelList.data.id)) { throw "本地服务缺少已配置的模型：$model" }
    Write-Host "  正在等待 $model 生成测试回复，首次加载可能需要一些时间。"
    $payload = @{
        model = $model
        messages = @(@{ role = 'user'; content = 'Reply with exactly OK.' })
        stream = $false
        max_tokens = 96
    }
    if ($endpoint.Port -eq 11434 -and $model -like 'qwen3*') {
        $payload.reasoning_effort = 'none'
    }
    $reply = Invoke-RestMethod "$base/chat/completions" -Method Post -Headers $headers `
        -ContentType 'application/json' -Body ($payload | ConvertTo-Json -Depth 5 -Compress) -TimeoutSec 60
    $answer = [string]($reply.choices | Select-Object -First 1 -ExpandProperty message).content
    if (-not $answer.Trim()) { throw "$model 未生成可用文本。" }
    Write-Host "  $model 已生成测试回复：$($answer.Trim())"
}

Write-Host "运行日志目录：$out"
if ($results.Values -contains $false) { exit 1 }
