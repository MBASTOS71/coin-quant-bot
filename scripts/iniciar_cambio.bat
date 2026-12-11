@echo off
REM Liga a simulacao PAPER de CAMBIO (OANDA) e o dashboard em http://localhost:5175
REM Roda ao lado da cripto (5173/8000) sem mexer nela. Sem dinheiro real.
REM Para desligar, feche as duas janelas pretas desta simulacao.
cd /d "%~dp0.."
if not exist .env.cambio (
  copy .env.cambio.example .env.cambio >nul
  echo.
  echo Criei o arquivo .env.cambio. Cole nele as chaves da conta de simulacao,
  echo salve, feche o Bloco de Notas e rode este arquivo de novo.
  notepad .env.cambio
  exit /b
)
set PYTHONIOENCODING=utf-8
start "coin-quant-bot cambio: motor (PAPER)" cmd /k "set ENV_FILE=.env.cambio&& .venv\Scripts\python -m scripts.run_local"
start "coin-quant-bot cambio: dashboard" cmd /k "cd frontend && set VITE_API_URL=http://localhost:8002&& set VITE_WS_URL=ws://localhost:8002/ws&& set VITE_INSTANCE=cambio&& npx vite --config vite.mercados.config.ts --port 5175 --strictPort --bypass-lock"
timeout /t 8 /nobreak >nul
start "" http://localhost:5175
