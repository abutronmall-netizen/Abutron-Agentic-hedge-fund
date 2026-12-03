.PHONY: install dev api test lint migrate docker

install:
	npm ci
	python3 -m venv .venv
	.venv/bin/pip install -r backend/requirements-dev.txt

dev:
	npm run dev

api:
	cd backend && ../.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

test:
	npm test
	npm run build
	.venv/bin/pytest -q backend
	.venv/bin/ruff check backend

lint:
	.venv/bin/ruff check backend

migrate:
	cd backend && ../.venv/bin/alembic upgrade head

docker:
	docker compose up --build
