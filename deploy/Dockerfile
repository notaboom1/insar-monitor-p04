# Local metadata service. Recipe supplied, Docker build not executed in this environment.
# Pin a platform-specific base digest after your infrastructure validation.
FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md requirements-runtime.lock /app/
COPY src /app/src
RUN pip install --no-cache-dir -c requirements-runtime.lock . \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/work/runs && chown -R appuser:appuser /app/work
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read()"]
CMD ["uvicorn", "insar_monitor.api:app", "--host", "0.0.0.0", "--port", "8000"]
