@echo off
chcp 65001 >nul
where git > nul 2>&1
if %errorlevel% neq 0 (
    echo Git 命令没找到，请先安装git客户端.
    pause
    exit /b
)

echo 先执行一个备份脚本，免得你配置丢失了捏
Miniconda3\python.exe bak_config_data.py

git pull --ff-only origin dafeiyu
if errorlevel 1 (
    echo 更新失败，请检查上方 Git 提示。
    pause
    exit /b 1
)
echo 更新完毕。
pause
