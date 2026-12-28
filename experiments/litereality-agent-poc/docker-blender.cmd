@echo off
if defined LR_PYTHON (
  "%LR_PYTHON%" "%~dp0docker_blender_proxy.py" %*
) else (
  "%~dp0.venv\Scripts\python.exe" "%~dp0docker_blender_proxy.py" %*
)
