@echo off
REM Liga a simulacao PAPER de ACOES EUA (Alpaca) e o dashboard em http://localhost:5174
REM Roda ao lado da cripto (5173/8000) sem mexer nela. Sem dinheiro real.
REM Para desligar, feche as duas janelas pretas desta simulacao.
cd /d "%~dp0.."
if not exist .env.acoes (
  copy .env.acoes.example .env.acoes >nul
  echo.
  echo Criei o arquivo .env.acoes. Cole nele as chaves da conta de simulacao,
  echo salve, feche o Bloco de Notas e rode este arquivo de novo.
  notepad .env.acoes
  exit /b
)
set PYTHONIOENCODING=utf-8
start "coin-quant-bot acoes: motor (PAPER)" cmd /k "set ENV_FILE=.env.acoes&& .venv\Scripts\python -m scripts.run_local"
start "coin-quant-bot acoes: dashboard" cmd /k "cd frontend && set VITE_API_URL=http://localhost:8001&& set VITE_WS_URL=ws://localhost:8001/ws&& set VITE_INSTANCE=acoes&& npx vite --config vite.mercados.config.ts --port 5174 --strictPort --bypass-lock"
timeout /t 8 /nobreak >nul
start "" http://localhost:5174
