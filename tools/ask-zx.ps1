<#
  ask-qwen.ps1 —— 按需唤起本地千问（llama-server）并提问。

  设计要点：
    * 不用时不占显存：本脚本不常驻，只在被调用时才检查/拉起模型。
    * 配置唯一来源是 C:\zenith\app\zx_data\client_config.json，
      与千问助手 GUI 共用同一份配置，不重复维护参数。
    * QwenApp.py 的 LlamaServerManager 明确支持"复用已在监听的外部进程"，
      因此这里直接拉起 llama-server 不会和 GUI 冲突；GUI 之后打开也会复用它。
    * 【省 token 的关键】大输入走 -File / -Stdin 直接喂给本地模型，
      内容不进调用方的上下文，调用方只读回结论。
    * 参数校验排在加载模型之前，写错不会白等一次 21GB 加载。

  用法：
    .\ask-qwen.ps1 "帮我解释一下这段报错"
    .\ask-qwen.ps1 -File app.log "这个日志里报错的原因是什么"      # 大文件不入调用方上下文
    Get-Content huge.log | .\ask-qwen.ps1 -Stdin "总结关键错误"
    .\ask-qwen.ps1 -File a.py -File b.py "这两个文件的差异要点"
    .\ask-qwen.ps1 "问题" -System "你是日志分析专家"
    .\ask-qwen.ps1 "问题" -StopAfter        # 问完立刻释放显存
    .\ask-qwen.ps1 -EnsureOnly              # 只把模型拉起来，不提问
    .\ask-qwen.ps1 -Stop                    # 卸载模型，释放显存
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]]$Prompt,

    [string[]]$File,
    [string]$System,
    [switch]$Stdin,

    [int]$StartTimeoutSec = 420,
    [int]$RequestTimeoutSec = 900,
    [int]$MaxTokens = 2048,
    [double]$Temperature = 0.7,
    [int]$MaxInputChars = 0,

    [switch]$Thinking,
    [switch]$StopAfter,
    [switch]$EnsureOnly,
    [switch]$Stop
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

# 尽早物化管道输入（仅 -Stdin 时才读，避免普通调用因 stdin 未关闭而挂起）
$pipedText = ''
if ($Stdin) { $pipedText = (@($input) -join "`n") }

$AppData    = 'C:\zenith\app\zx_data'
$ConfigPath = Join-Path $AppData 'client_config.json'
$LogOut     = Join-Path $AppData 'ondemand_server.out.log'
$LogErr     = Join-Path $AppData 'ondemand_server.err.log'
# 停机标记：写了之后常驻守护不会自动把模型拉回来，否则 -Stop 只能生效几秒
$PauseFile  = Join-Path $AppData 'model_paused.flag'

function Get-QwenConfig {
    if (-not (Test-Path -LiteralPath $ConfigPath)) { throw "找不到配置文件：$ConfigPath" }
    return (Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json)
}

function Get-BaseUrl($cfg) { return ('http://{0}:{1}' -f $cfg.host, $cfg.port) }

# /health 返回 200 才算真正就绪（端口开着但权重还在加载时会返回 503）
function Test-QwenReady($cfg) {
    try {
        $r = Invoke-WebRequest -Uri ((Get-BaseUrl $cfg) + '/health') -TimeoutSec 4 -UseBasicParsing
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

function Get-QwenOwnerPid($cfg) {
    $c = Get-NetTCPConnection -LocalPort ([int]$cfg.port) -State Listen -ErrorAction SilentlyContinue
    if ($c) { return @($c)[0].OwningProcess }
    return $null
}

function Start-QwenServer($cfg) {
    foreach ($p in @($cfg.server_exe, $cfg.model_file)) {
        if (-not (Test-Path -LiteralPath $p)) { throw "缺少必需文件：$p" }
    }

    # 参数与 QwenApp.py 的 LlamaServerManager.build_cmd() 保持一致
    $a = @(
        '-m', ('"{0}"' -f $cfg.model_file),
        '--host', $cfg.host, '--port', "$($cfg.port)",
        '-ngl', "$($cfg.gpu_layers)", '-c', "$($cfg.ctx_size)",
        '--parallel', "$($cfg.parallel)",
        '--batch-size', "$($cfg.batch_size)",
        '--ubatch-size', "$($cfg.ubatch_size)",
        '--cache-type-k', "$($cfg.cache_k)", '--cache-type-v', "$($cfg.cache_v)"
    )
    if ($cfg.flash_attn)       { $a += @('-fa', 'on') }
    if ($cfg.jinja)            { $a += @('--jinja') }
    if ($cfg.reasoning_effort) { $a += @('--reasoning-effort', "$($cfg.reasoning_effort)") }
    if ($cfg.mmproj_on_main -and $cfg.mmproj -and (Test-Path -LiteralPath $cfg.mmproj)) {
        $a += @('--mmproj', ('"{0}"' -f $cfg.mmproj))
    }
    if ($cfg.lora_path -and (Test-Path -LiteralPath $cfg.lora_path)) {
        $a += @('--lora', ('"{0}"' -f $cfg.lora_path))
    }
    if ($cfg.extra_args) { $a += @($cfg.extra_args) }

    Write-Host ("[千问] 模型未运行，正在按需加载 {0} ..." -f (Split-Path $cfg.model_file -Leaf)) -ForegroundColor DarkGray

    Start-Process -FilePath $cfg.server_exe -ArgumentList $a `
        -WorkingDirectory (Split-Path $cfg.server_exe) -WindowStyle Hidden `
        -RedirectStandardOutput $LogOut -RedirectStandardError $LogErr | Out-Null
}

function Wait-QwenReady($cfg, $timeoutSec) {
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt $timeoutSec) {
        if (Test-QwenReady $cfg) { return $true }
        if (-not (Get-QwenOwnerPid $cfg) -and $sw.Elapsed.TotalSeconds -gt 8) {
            throw ("模型进程启动后退出，详见日志：$LogErr")
        }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Assert-QwenReady($cfg) {
    if (Test-QwenReady $cfg) { Clear-QwenPause; return }
    Clear-QwenPause
    Start-QwenServer $cfg
    if (-not (Wait-QwenReady $cfg $StartTimeoutSec)) {
        throw ("模型在 {0} 秒内未就绪，详见日志：{1}" -f $StartTimeoutSec, $LogErr)
    }
    Write-Host '[千问] 模型已就绪。' -ForegroundColor DarkGray
}

function Clear-QwenPause {
    if (Test-Path -LiteralPath $PauseFile) {
        try { Remove-Item -LiteralPath $PauseFile -Force } catch {}
    }
}

function Stop-QwenServer($cfg) {
    # 必须先置停机标记：常驻守护每 5 秒检查一次，不置的话它会在几秒内
    # 把模型重新拉起来，"-Stop 已释放显存"就只是一句空话。
    try {
        [System.IO.File]::WriteAllText($PauseFile, (Get-Date).ToString('s'),
            (New-Object System.Text.UTF8Encoding($false)))
    } catch {}

    $ownerPid = Get-QwenOwnerPid $cfg
    if (-not $ownerPid) {
        Write-Host "[千问] 模型本来就没在运行（已置停机标记，守护不会自动拉起）。" -ForegroundColor DarkGray
        return
    }

    # 不吞错误：停不掉就必须让调用方知道
    try { Stop-Process -Id $ownerPid -Force -ErrorAction Stop }
    catch { throw ("停止模型失败（pid={0}）：{1}" -f $ownerPid, $_.Exception.Message) }

    # 释放 21GB 显存需要数秒，必须等端口真正关闭再报成功，否则是谎报
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt 30) {
        if (-not (Get-QwenOwnerPid $cfg)) { break }
        Start-Sleep -Milliseconds 500
    }
    if (Get-QwenOwnerPid $cfg) {
        throw ("模型进程 pid={0} 已收到停止信号，但 30 秒内端口 {1} 仍未释放，请手动检查。" -f $ownerPid, $cfg.port)
    }
    Write-Host ("[千问] 已卸载模型，显存已释放（{0:N1} 秒）。" -f $sw.Elapsed.TotalSeconds) -ForegroundColor DarkGray
}

# 读参考文件。内容只在进程内流转，绝不 Write-Host，避免污染调用方上下文。
function Read-ContextFile($path) {
    if (-not (Test-Path -LiteralPath $path)) { throw "找不到文件：$path" }
    $item = Get-Item -LiteralPath $path
    if ($item.PSIsContainer) { throw "这是一个目录，不是文件：$path" }
    $text = Get-Content -LiteralPath $path -Raw -Encoding UTF8
    return ("----- 文件 {0}（{1} 字符）-----`n{2}" -f $path, $text.Length, $text)
}

function Invoke-QwenChat($cfg, $text) {
    $msgs = @()
    if ($System) { $msgs += @{ role = 'system'; content = $System } }
    $msgs += @{ role = 'user'; content = $text }

    $payload = [ordered]@{
        model       = 'local'
        messages    = $msgs
        max_tokens  = $MaxTokens
        temperature = $Temperature
        stream      = $false
    }
    if (-not $Thinking) { $payload['chat_template_kwargs'] = @{ enable_thinking = $false } }

    $json  = $payload | ConvertTo-Json -Depth 10 -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)

    $resp = Invoke-RestMethod -Uri ((Get-BaseUrl $cfg) + '/v1/chat/completions') -Method Post `
        -ContentType 'application/json; charset=utf-8' -Body $bytes -TimeoutSec $RequestTimeoutSec

    $msg = $resp.choices[0].message
    if ($Thinking -and $msg.reasoning_content) {
        Write-Host '--- 思考过程 ---' -ForegroundColor DarkGray
        Write-Host $msg.reasoning_content -ForegroundColor DarkGray
        Write-Host '--- 回答 ---' -ForegroundColor DarkGray
    }
    return $msg.content
}

# ---------------- main ----------------
$cfg = Get-QwenConfig

if ($Stop) { Stop-QwenServer $cfg; return }

if ($EnsureOnly) {
    Assert-QwenReady $cfg
    Write-Host ("[千问] 服务地址：{0}" -f (Get-BaseUrl $cfg)) -ForegroundColor DarkGray
    return
}

# ---- 组装上下文（大输入在这里被本地模型直接消费，不进调用方上下文）----
$ctxParts = @()
if ($Stdin -and $pipedText.Trim()) { $ctxParts += $pipedText }
if ($File) { foreach ($f in $File) { $ctxParts += (Read-ContextFile $f) } }

$question = ($Prompt -join ' ').Trim()
if (-not $question) { throw '没有提供问题内容。用法：ask-qwen.ps1 "你的问题"' }

$text = $question
if ($ctxParts.Count -gt 0) {
    $ctx = $ctxParts -join "`n`n"

    # 预算：按 CJK 最坏情况 1 字符 ≈ 1 token 估算，超出就报错而不是静默截断
    $budget = $MaxInputChars
    if ($budget -le 0) {
        $budget = [int]([int]$cfg.ctx_size - $MaxTokens - 1024)
        if ($budget -lt 2000) { $budget = 2000 }
    }
    $total = $ctx.Length + $question.Length
    if ($total -gt $budget) {
        throw ("输入 {0} 字符超过本次预算 {1} 字符（上下文 {2} token）。`n请拆分后分批送，或显式提高上限：-MaxInputChars <n>（内容以英文为主时可放宽到 2-3 倍）" -f $total, $budget, $cfg.ctx_size)
    }
    Write-Host ("[千问] 参考 {0} 段输入，共 {1} 字符" -f $ctxParts.Count, $ctx.Length) -ForegroundColor DarkGray

    $text = "请基于以下资料回答最后的问题。资料可能很长，先通读再作答。`n`n$ctx`n`n===== 问题 =====`n$question"
}

Assert-QwenReady $cfg
$answer = Invoke-QwenChat $cfg $text
$answer

if ($StopAfter) { Stop-QwenServer $cfg }
