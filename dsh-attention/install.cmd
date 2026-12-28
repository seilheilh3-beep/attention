@echo off
setlocal DisableDelayedExpansion
echo Attention - Quit DeepSeek Harness completely before installation.
echo Keep this folder in place while the plugin is installed.
call dsh.cmd plugin --profile desktop add "%~dp0."
set "status=%errorlevel%"
if "%status%"=="0" echo Installed. Restart DSH and type /attention in a conversation.
if not "%status%"=="0" echo Installation failed. See the DSH message above.
if not defined CI pause
exit /b %status%
