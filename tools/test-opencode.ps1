[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateScript({ -not [string]::IsNullOrWhiteSpace($_) })]
    [string]$Prompt = 'Reply with exactly OK.'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$configPath = Join-Path $root 'config.json'

try {
    $config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
} catch {
    throw "Could not read valid JSON from $configPath."
}

$endpoint = [string]$config.openai.api
$model = [string]$config.chatgpt.model
$bridge = $null
if (-not [uri]::TryCreate($endpoint, [UriKind]::Absolute, [ref]$bridge) -or
    $bridge.Scheme -ne 'http' -or -not $bridge.IsLoopback -or
    $bridge.AbsolutePath.TrimEnd('/') -ne '/v1') {
    throw 'Set openai.api in config.json to the local OpenCode bridge URL, such as http://127.0.0.1:4097/v1.'
}
if ([string]::IsNullOrWhiteSpace($model)) {
    throw 'Set chatgpt.model in config.json to the OpenCode model ID.'
}

$base = $bridge.GetLeftPart([UriPartial]::Path).TrimEnd('/')
try {
    $models = Invoke-RestMethod -Uri "$base/models" -TimeoutSec 5
} catch {
    throw "Could not reach the OpenCode bridge at $base. Check that the bridge is running."
}
if ($model -cnotin @($models.data.id)) {
    throw "The local bridge does not list the configured model '$model'. Check chatgpt.model in config.json."
}

$body = @{
    model = $model
    stream = $false
    messages = @(@{ role = 'user'; content = $Prompt })
} | ConvertTo-Json -Depth 5 -Compress

try {
    $reply = Invoke-RestMethod -Uri "$base/chat/completions" -Method Post `
        -ContentType 'application/json; charset=utf-8' `
        -Body ([Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 60
} catch {
    $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
    $message = switch ($status) {
        504 { "OpenCode timed out generating a reply with '$model' (HTTP 504). Check the provider quota and retry messages in the OpenCode log." }
        0 { "Could not complete the request to the OpenCode bridge at $base." }
        default { "OpenCode completion failed (HTTP $status) for '$model'. Check the OpenCode server log." }
    }
    [Console]::Error.WriteLine($message)
    exit 1
}

$choice = $reply.choices | Select-Object -First 1
$answer = [string]$choice.message.content
if ([string]::IsNullOrWhiteSpace($answer)) {
    throw 'OpenCode returned no reply text.'
}
Write-Output $answer
