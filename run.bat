@echo off
python -m src.main %*

:wait_loop
set /p cmd_input="Введите 'exit' для выхода: "
if /I "%cmd_input%"=="exit" exit /b
goto wait_loop