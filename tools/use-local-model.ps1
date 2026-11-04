<#
  use-local-model.ps1 —— 一条命令切换本地 llama-server 的权重。

  为什么需要它：DSH 的模型选择器只是"标签"，8080 上真正加载哪套权重
  由 C:\zenith\app\zx_data\client_config.json 决定。换权重 = 改配置 + 重启进程。

  用法：
    .\use-local-model.ps1 list      # 看当前加载的是哪个
    .\use-local-model.ps1 gptoss    # 切到 GPT-OSS 20B 无审查（64K）
    .\use-local-model.ps1 gemma     # 切到 Gemma4 26B-A4B 无审查
    .\use-local-model.ps1 35b       # 切到 Qwen3.6 35B-A3B 无审查（MoE·快）
    .\use-local-model.ps1 27b       # 切到 Qwen3.8 27B 无审查（稳）
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('list', 'now', 'gptoss', 'gemma', '35b', '27b')]
    [string]$Name = 'list'
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

$AppDir  = 'C:\zenith\app'
$AppData = Join-Path $AppDir 'zx_data'
$Cfg     = Join-Path $AppData 'client_config.json'
$Ask     = 'C:\zenith\tools\ask-qwen.ps1'
$Switcher = Join-Path $AppDir '切换模型配置.py'
$Python  = 'C:\Users\adong\miniconda3\python.exe'
if (-not (Test-Path $Python)) { $Python = 'python' }

# 切换模型配置.py 里的序号 → 名称
$Map = [ordered]@{ gptoss = '4'; gemma = '3'; '35b' = '2'; '27b' = '1' }

function Show-Current {
    $c = Get-Content -LiteralPath $Cfg -Raw -Encoding UTF8 | ConvertFrom-Json
    $leaf = Split-Path $c.model_file -Leaf
    Write-Host ''
    Write-Host ('  当前权重 : ' + $leaf) -ForegroundColor Cyan
    Write-Host ('  标签     : ' + $c.label) -ForegroundColor DarkGray
    Write-Host ('  ctx/ngl  : ' + $c.ctx_size + ' / ' + $c.gpu_layers) -ForegroundColor DarkGray
    $conn = Get-NetTCPConnection -LocalPort ([int]$c.port) -State Listen -ErrorAction SilentlyContinue
    if ($conn) {
        $health = 'dead'
        try {
            $h = Invoke-WebRequest -Uri ('http://' + $c.host + ':' + $c.port + '/health') -TimeoutSec 4 -UseBasicParsing
            if ($h.StatusCode -eq 200) { $health = 'ready' }
        } catch {}
        Write-Host ('  服务     : 运行中 pid ' + @($conn)[0].OwningProcess + ' / ' + $health) -ForegroundColor DarkGray
    } else {
        Write-Host '  服务     : 未运行（首次调用会自动加载）' -ForegroundColor DarkGray
    }
    Write-Host ''
}

if ($Name -eq 'list' -or $Name -eq 'now') {
    Show-Current
    Write-Host '  可切换 : gptoss / gemma / 35b / 27b' -ForegroundColor DarkGray
    exit 0
}

$idx = $Map[$Name]
Write-Host "[切换] 目标 = $Name（序号 $idx）" -ForegroundColor Yellow

& $Python $Switcher $idx
if ($LASTEXITCODE -ne 0) { throw "配置切换失败，退出码 $LASTEXITCODE" }

# 重启进程：先 Stop（会置停机标记，防止守护进程 5 秒内把旧模型拉回来），
# 再 EnsureOnly（会清标记 + 按新配置拉起 + 等 /health 200）。
& powershell -NoProfile -ExecutionPolicy Bypass -File $Ask -Stop       | Out-Host
& powershell -NoProfile -ExecutionPolicy Bypass -File $Ask -EnsureOnly | Out-Host

Show-Current
Write-Host '[完成] DSH 模型选择器请选同名的那一条（标签与实际权重需一致）。' -ForegroundColor Green
