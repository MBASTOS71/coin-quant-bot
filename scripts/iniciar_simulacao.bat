@echo off
REM Liga a simulacao PAPER (sem dinheiro real) e o dashboard no Windows.
REM Duplo clique neste arquivo. Para desligar, feche as duas janelas pretas.
REM A simulacao retoma de onde parou (data\state\paper_state.pkl).
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
start "coin-quant-bot: motor (PAPER)" cmd /k ".venv\Scripts\python -m scripts.run_local"
start "coin-quant-bot: dashboard" cmd /k "cd frontend && npx vite"
timeout /t 8 /nobreak >nul
start "" http://localhost:5173
