# 千问助手 · 安装「模型常驻 + 开机自启」
# 作用：登录 Windows 后自动在后台把模型加载好，之后打开千问助手就是秒开。
# 不需要管理员权限（放在当前用户的启动文件夹里）。
#
# 重要：常驻会一直占着约 10GB 内存 + 10GB 显存。
# 用 -IdleMinutes N 可以让它空闲 N 分钟后自动卸载模型，把内存还给系统。
# 例：powershell -File 安装开机自启.ps1 -IdleMinutes 30
param([switch]$Uninstall, [int]$IdleMinutes = 0)

$ErrorActionPreference = 'Stop'

$AppDir   = 'C:\zenith\app'
$KeepPy   = Join-Path $AppDir 'keepalive.py'
$Pythonw  = 'C:\Users\adong\miniconda3\pythonw.exe'
$KeepCfg  = Join-Path $AppDir 'zx_data\model_keepalive.json'
$Startup  = [Environment]::GetFolderPath('Startup')
$Link     = Join-Path $Startup '千问助手-模型常驻.lnk'

function Write-Cfg($enabled, $idle) {
  $dir = Split-Path $KeepCfg -Parent
  if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
  $obj = [ordered]@{
    enabled          = [bool]$enabled
    idle_timeout_min = [int]$idle
    updated          = (Get-Date).ToString('s')
  }
  # 注意：必须用 UTF8 无 BOM 的写法。PowerShell 5 的 -Encoding UTF8 会写 BOM，
  # 而 Python 用 utf-8 解析会抛 "Unexpected UTF-8 BOM" 并静默回退默认值。
  $json = $obj | ConvertTo-Json
  [System.IO.File]::WriteAllText($KeepCfg, $json, (New-Object System.Text.UTF8Encoding($false)))
}

Write-Host '=============================================='
if ($Uninstall) {
  Write-Host ' 卸载「模型常驻 + 开机自启」'
  Write-Host '=============================================='
  Write-Cfg $false 0
  if (Test-Path $Link) { Remove-Item $Link -Force; Write-Host "  已删除启动项：$Link" }
  # 停掉守护进程与模型
  Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like '*keepalive.py*' } |
    ForEach-Object { Write-Host "  停止守护 pid=$($_.ProcessId)"; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  $conn = Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue
  if ($conn) {
    Write-Host "  停止模型服务 pid=$($conn.OwningProcess)"
    Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
  }
  Write-Host ''
  Write-Host '  已关闭。之后打开千问助手会像以前一样自己加载模型（约 10 秒）。'
  Write-Host ''
  exit 0
}

Write-Host ' 安装「模型常驻 + 开机自启」'
Write-Host '=============================================='
foreach ($p in @($KeepPy, $Pythonw)) {
  if (-not (Test-Path $p)) { Write-Host "  [错误] 找不到：$p"; exit 1 }
}

Write-Cfg $true $IdleMinutes
if ($IdleMinutes -gt 0) { Write-Host "  已开启常驻：空闲 $IdleMinutes 分钟后自动卸载模型（释放内存）" } else { Write-Host '  已开启常驻：一直保留模型（空闲也不卸载）' }

# 创建启动快捷方式，参数里带 --minimized 无意义，pythonw 本身无窗口
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($Link)
$sc.TargetPath = $Pythonw
$sc.Arguments  = '"' + $KeepPy + '"'
$sc.WorkingDirectory = $AppDir
$sc.Description = '千问助手模型常驻守护（保持模型已加载，实现秒开）'
if (Test-Path (Join-Path $AppDir 'zx_data\zenith.ico')) {
  $sc.IconLocation = (Join-Path $AppDir 'zx_data\zenith.ico')
}
$sc.Save()
Write-Host "  已创建开机启动项：$Link"

# 立刻启动一次，不用等下次开机
$running = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like '*keepalive.py*' }
if ($running) {
  Write-Host '  守护进程已在运行'
} else {
  Start-Process -FilePath $Pythonw -ArgumentList ('"' + $KeepPy + '"') -WorkingDirectory $AppDir -WindowStyle Hidden
  Write-Host '  已启动守护进程'
}

# 等模型就绪
Write-Host '  正在预热模型（首次约需 10-15 秒）...'
$ok = $false
for ($i = 0; $i -lt 60; $i++) {
  Start-Sleep -Seconds 1
  try {
    $r = Invoke-WebRequest 'http://127.0.0.1:8080/health' -TimeoutSec 2 -UseBasicParsing
    if ($r.StatusCode -eq 200) { $ok = $true; break }
  } catch { }
}
Write-Host ''
if ($ok) {
  Write-Host '  ✅ 模型已常驻内存。现在打开千问助手是秒开。'
  Write-Host ''
  Write-Host '  说明：占约 10GB 内存 + 10GB 显存。要立刻释放就运行 关闭模型常驻.bat。'
} else {
  Write-Host '  ⚠ 模型预热超时，请查看 zx_data\keepalive.log 与 llama_error.log。'
}
Write-Host ''
