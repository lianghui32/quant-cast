@echo off
REM 批量导出待出片因子 -> 内容包（必须在普通终端跑：导出要写 Factor-Factory 的 SQLite）
REM 用法：  scripts\export_batch.cmd           导出全部待出片因子
REM         scripts\export_batch.cmd 3         只导出前 3 支（试跑）
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1

set FF=D:\Axm\股票助手\Factor-Factory
set OUT=%~dp0..\data\inputs\factorfactory
set LIMIT=%1

echo == 从本地因子池读取待出片因子 ==
"%~dp0..\.venv\Scripts\python.exe" "%~dp0_list_todo.py" %LIMIT% > "%TEMP%\todo_ids.txt"
if errorlevel 1 exit /b 1

for /f "usebackq tokens=1" %%i in ("%TEMP%\todo_ids.txt") do (
    echo.
    echo ==> 导出 %%i
    "%FF%\.venv\Scripts\python.exe" "%FF%\scripts\export_quantcast.py" --program factor_focus --target %%i --out "%OUT%"
    if errorlevel 1 echo [!] %%i 导出失败（可能信号缓存缺失，见 refresh_fresh_signals.py）
)

echo.
echo == 导出完成，回到 quant-cast 出片： ==
echo    ..\factor_episode.cmd --pack data\inputs\factorfactory\^<包目录^>
