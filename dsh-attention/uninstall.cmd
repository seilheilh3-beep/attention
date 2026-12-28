@echo off
setlocal DisableDelayedExpansion
echo Attention - Quit DeepSeek Harness completely before removal.
call dsh.cmd plugin --profile desktop remove dsh-attention
set "status=%errorlevel%"
if "%status%"=="0" echo Plugin removed. Conversation history was preserved.
if not "%status%"=="0" echo Removal failed. See the DSH message above.
if not defined CI pause
exit /b %status%
