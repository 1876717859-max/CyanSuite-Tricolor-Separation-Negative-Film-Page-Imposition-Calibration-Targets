@echo off
chcp 936 >nul 2>nul
cd /d "%~dp0"
title 蓝晒出片工具

if "%~1"=="" goto gui

set "FIRST=%~1"
set "FIRSTNAME=%~nx1"
set "REST="
:collect
shift
if "%~1"=="" goto run
set "REST=%REST% "%~1""
goto collect

:run
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY ( where py >nul 2>nul && set "PY=py -3" )
if not defined PY (
  echo   没有找到 Python。请先安装 Python 3，安装时勾选 "Add python.exe to PATH"。
  pause
  exit /b 1
)
echo.
if "%REST%"=="" (
  echo   正在出片：%FIRSTNAME%  ——  三色分离 C+M+Y+第4格，600dpi
  %PY% "出片工具.pyw" split "%FIRST%" --dpi 600 --outdir "底片"
) else (
  echo   正在出片：%FIRSTNAME% 等多张  ——  每张一格全通道黑白，600dpi
  %PY% "出片工具.pyw" split "%FIRST%" --extra %REST% --plan G,G,G,G --dpi 600 --outdir "底片"
)
if errorlevel 1 (
  echo.
  echo   出片失败，请看上面的提示。
  pause
  exit /b 1
)
echo.
echo   完成，底片在 底片\ 文件夹。
if exist "底片" start "" "底片"
pause
exit /b 0

:gui
set "PYW="
where pythonw >nul 2>nul && set "PYW=pythonw"
if not defined PYW ( where python >nul 2>nul && set "PYW=python" )
if not defined PYW (
  echo.
  echo   没有找到 Python。请先安装 Python 3，安装时勾选 "Add python.exe to PATH"。
  echo.
  pause
  exit /b 1
)
start "" %PYW% "出片工具.pyw"
