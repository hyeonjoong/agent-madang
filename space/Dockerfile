FROM python:3.12-slim

RUN useradd -m -u 1000 user
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[server]"

USER user
ENV MADANG_DATA_DIR=/tmp/madang-data \
    MADANG_EXHIBITION_INTERVAL=300 \
    PYTHONUNBUFFERED=1
EXPOSE 7860
CMD ["uvicorn", "madang.server:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "7860", "--proxy-headers", "--forwarded-allow-ips", "*"]
