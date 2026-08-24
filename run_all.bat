@echo off
echo Starting India AQI Intelligence Dashboard...

echo Starting FastAPI Backend...
start "Backend (FastAPI)" cmd /k ".\.venv\Scripts\activate && uvicorn app:app --reload --port 8000"

echo Starting React/Vite Frontend...
start "Frontend (Vite)" cmd /k "cd aqi-dashboard && npm run dev"

echo Both services have been started in separate windows!
pause
