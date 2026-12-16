# Two images from one file, each with only its own code:
#   docker build --target core  -t peaje-core  backend   # local network: tickets and exit. No pey code inside.
#   docker build --target pagos -t peaje-pagos backend   # pey integration: payment page, links, webhook.
# Stdlib only: no pip install, small and auditable images.

FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STORE=sqlite \
    PORT=8080
RUN useradd --system --uid 10001 --no-create-home peaje \
    && mkdir /data && chown peaje /data
WORKDIR /app
COPY src/peaje/__init__.py peaje/__init__.py
COPY src/peaje/common peaje/common
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
    CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=2)"

FROM base AS core
LABEL org.opencontainers.image.title="peaje-core" \
      org.opencontainers.image.description="Peaje: tickets and exit validation. Runs in the parking lot's local network."
COPY src/peaje/core peaje/core
ENV SQLITE_PATH=/data/core.db
USER peaje
CMD ["python", "-m", "peaje.core"]

FROM base AS pagos
LABEL org.opencontainers.image.title="peaje-pagos" \
      org.opencontainers.image.description="Peaje: pey integration (payment page, payment links, webhooks)."
COPY src/peaje/pagos peaje/pagos
ENV SQLITE_PATH=/data/pagos.db
USER peaje
CMD ["python", "-m", "peaje.pagos"]
