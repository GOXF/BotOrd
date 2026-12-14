@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist "target\release\runnorm-core.exe" (
  cargo build --release --offline --locked --target-dir target -p runnorm-core
  if errorlevel 1 goto failed
)
python -E -s -B -X utf8 -m runnorm local
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo RunNorm could not start. No files were reset.
pause
popd
exit /b 1
