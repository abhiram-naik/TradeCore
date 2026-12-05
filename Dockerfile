# syntax=docker/dockerfile:1
# TradeCore production image: one container serving the API, WebSockets, the
# compiled C++ engine (as a Python extension) and the built React app.

# ---- 1. frontend --------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- 2. C++ engine -> Python wheel ---------------------------------------
# The full python image already ships g++; scikit-build-core fetches CMake and
# Ninja from PyPI as build dependencies, so no apt step is needed.
FROM python:3.12 AS engine
WORKDIR /engine
COPY engine/ ./
RUN rm -rf build && pip wheel --no-cache-dir --wheel-dir /wheels .

# ---- 3. runtime ---------------------------------------------------------
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=10000 STATIC_DIR=/app/static
RUN useradd --create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY backend/requirements.txt ./
COPY --from=engine /wheels /wheels
RUN pip install --no-cache-dir -r requirements.txt /wheels/*.whl && rm -rf /wheels
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./
COPY --from=web /web/dist ./static
USER app
EXPOSE 10000
# One worker on purpose: the order books live in this process's memory.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
