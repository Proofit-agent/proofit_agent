"""Vercel Services의 FastAPI 진입점. 로컬 단일 프로세스 서버는 기존 팩터리를 사용한다."""
from backend.app.api.greenhouse import create_app

app = create_app(serverless=True)
