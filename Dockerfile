FROM node:22-alpine AS frontend
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html tsconfig.json tsconfig.app.json tsconfig.node.json vite.config.ts ./
COPY src ./src
RUN npm run build

FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN groupadd --system abutron && useradd --system --gid abutron abutron
ARG INSTALL_CTRADER=false
COPY backend/requirements.txt backend/requirements-brokers.txt /app/backend/
RUN pip install -r /app/backend/requirements.txt && if [ "$INSTALL_CTRADER" = "true" ]; then pip install -r /app/backend/requirements-brokers.txt; fi
COPY backend /app/backend
COPY --from=frontend /build/dist /app/dist
RUN chown -R abutron:abutron /app
USER abutron
WORKDIR /app/backend
ENV FRONTEND_DIST=/app/dist AUTO_CREATE_SCHEMA=false
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)" || exit 1
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
