@echo off
REM Liga o painel PAPER da "tendencia semanal" (BTC/ETH, media de 200 dias) em http://localhost:5176
REM Sem dinheiro real e sem chaves. Para desligar, feche a janela preta.
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
start "coin-quant-bot: tendencia semanal (PAPER)" cmd /k ".venv\Scripts\python -m scripts.run_trend"
timeout /t 5 /nobreak >nul
start "" http://localhost:5176
