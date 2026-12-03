FROM python:3.12-slim
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl tini \
    libnss3 libgbm1 libasound2 libatk-bridge2.0-0 libgtk-3-0 fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requisitos.txt .
RUN pip install --no-cache-dir -r requisitos.txt \
    && python -m playwright install --with-deps chromium

COPY . .
RUN mkdir -p /data

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-u", "main.py"]
