FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY mcpeers ./mcpeers
ENV PATH=/app/.venv/bin:$PATH GATEWAY_STATE=/data IOL_TARGET=mock
VOLUME /data
EXPOSE 8766
CMD ["python", "-m", "mcpeers.gateway.server", "--host", "0.0.0.0", "--port", "8766"]
