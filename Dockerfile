FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project
COPY src src
RUN uv sync --locked --no-editable
USER 65534
CMD ["/app/.venv/bin/data-mcp"]
