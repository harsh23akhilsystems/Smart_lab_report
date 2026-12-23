# 1) React screens (frontend/ → src/app/static/react/), the same build as `make ui`.
FROM node:26-bookworm-slim AS ui
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
# The whole project (minus .dockerignore), as locally: Tailwind finds the class names in the same files.
COPY . /build/
RUN npm run build

# 2) Page CSS (src/app/static/css/input.css → app.css), the same build as `make css`.
FROM python:3.12-slim-bookworm AS css
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /uvx /bin/
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --only-group dev --no-install-project
COPY . ./
ENV TAILWINDCSS_VERSION=v4.3.5
RUN uv run --no-sync tailwindcss -i src/app/static/css/input.css -o src/app/static/css/app.css --minify

# 3) The app.
FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    libatomic1 \
    libgl1 \
    libglib2.0-0 \
    libxrender1 \
    libxext6 \
    libsm6 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /uvx /bin/

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONPATH=/app/src \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
# Chromium for the PDF export (Playwright), as `make install` does locally.
RUN playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*

COPY src/ ./src/
COPY --from=ui /build/src/app/static/react/ ./src/app/static/react/
COPY --from=css /build/src/app/static/css/app.css ./src/app/static/css/app.css
COPY assets/ ./assets/
COPY content/ ./content/

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"

CMD ["uvicorn", "app.main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
