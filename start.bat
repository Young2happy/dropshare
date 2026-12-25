@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title DropShare 文件传输服务

echo ============================================================
echo    DropShare 文件传输服务
echo ============================================================
echo.

set "PY="
set "PYSRC="

rem ---------- 1) 本目录 runtime\python.exe（便携版） ----------
if exist "%~dp0runtime\python.exe" (
    set "PY=%~dp0runtime\python.exe"
    set "PYSRC=本目录 runtime"
    goto found
)

rem ---------- 2) 用户目录安装的 Python 3 ----------
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if not defined PY if exist "%%~fD\python.exe" (
        set "PY=%%~fD\python.exe"
        set "PYSRC=%%~fD"
    )
)
if defined PY goto found

rem ---------- 3) C:\Python3x ----------
for /d %%D in ("C:\Python3*") do (
    if not defined PY if exist "%%~fD\python.exe" (
        set "PY=%%~fD\python.exe"
        set "PYSRC=%%~fD"
    )
)
if defined PY goto found

rem ---------- 4) 系统 PATH 里的 python（跳过商店占位别名） ----------
for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PY (
        echo %%P | find /i "WindowsApps" >nul
        if errorlevel 1 (
            set "PY=%%P"
            set "PYSRC=PATH"
        )
    )
)
if defined PY goto found

rem ---------- 5) 豆包 / LarkShell 附带的 Python 运行时 ----------
for /d %%D in ("%APPDATA%\LarkShell\sandbox_runtime\bases\*") do (
    if not defined PY if exist "%%~fD\python\python.exe" (
        set "PY=%%~fD\python\python.exe"
        set "PYSRC=豆包附带运行时"
    )
)
if defined PY goto found

echo  [X] 没找到可用的 Python 3，服务无法启动。
echo.
echo  解决办法（二选一）：
echo    1. 安装 Python 3（推荐，以后双击就行）：
echo         在 PowerShell 里执行  winget install Python.Python.3.12
echo       装好后重新双击本文件。
echo    2. 找一个便携版 python.exe，放进本目录的 runtime 文件夹。
echo.
pause
exit /b 1

:found
"!PY!" -c "import sys;sys.exit(0 if sys.version_info[0]==3 else 1)" >nul 2>&1
if errorlevel 1 (
    echo  [X] 这个 Python 不可用或版本过低：!PY!
    echo      请装 Python 3 后重试：winget install Python.Python.3.12
    echo.
    pause
    exit /b 1
)

echo  解释器 : !PY!
echo  来源   : !PYSRC!
echo.

if not exist "shared" mkdir "shared"

"!PY!" "%~dp0server.py" --root "%~dp0shared" --port 8000 --open

echo.
echo  服务已退出，按任意键关闭窗口
pause >nul