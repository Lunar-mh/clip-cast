param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "status")]
    [string]$Action = "start"
)

$ErrorActionPreference = "Stop"
$AppDir = $PSScriptRoot
$PidFile = Join-Path $AppDir "clipcast.pid"
$ServerPy = Join-Path $AppDir "clipcast_server.py"
$Port = 18371

function Resolve-PythonW {
    $candidates = @()
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) { $candidates += $cmd.Source }

    $codexPyw = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
    $candidates += $codexPyw

    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) {
            return $p
        }
    }
    throw "未找到 pythonw.exe"
}

function Stop-ClipCast {
    if (Test-Path $PidFile) {
        $oldPid = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ($oldPid -and ($oldPid -match '^\d+$')) {
            Stop-Process -Id ([int]$oldPid) -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 300
        }
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
    # 兜底清理仍占用 clipcast_server.py 的进程
    Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*clipcast_server.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

switch ($Action) {
    "stop" {
        Stop-ClipCast
        Write-Host "[ClipCast] 服务已停止。" -ForegroundColor Yellow
    }
    "start" {
        Stop-ClipCast
        $pyw = Resolve-PythonW
        Start-Process -FilePath $pyw -ArgumentList @("`"$ServerPy`"") -WorkingDirectory $AppDir -WindowStyle Hidden
        $ok = $false
        for ($i = 0; $i -lt 15; $i++) {
            Start-Sleep -Milliseconds 200
            try {
                $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/status" -TimeoutSec 2
                if ($r.ok) {
                    $ok = $true
                    break
                }
            } catch {
            }
        }
        if ($ok) {
            Write-Host "[ClipCast] 已在后台启动！" -ForegroundColor Green
            Write-Host "[ClipCast] 平板浏览器访问: http://192.168.137.1:$Port" -ForegroundColor Cyan
        } else {
            Write-Host "[ClipCast] 启动超时或失败，请检查端口 $Port。" -ForegroundColor Red
            exit 1
        }
    }
    "status" {
        try {
            $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/status" -TimeoutSec 2
            $r | ConvertTo-Json -Compress
        } catch {
            Write-Host "[ClipCast] 未运行。" -ForegroundColor Yellow
            exit 1
        }
    }
}
