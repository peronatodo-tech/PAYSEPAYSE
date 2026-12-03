FROM python:3.12-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl tini xvfb xauth \
    libnss3 libnspr4 libgbm1 libasound2 libatk1.0-0 libatk-bridge2.0-0 \
    libatspi2.0-0 libgtk-3-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 \
    libxdamage1 libxfixes3 libxrandr2 libpango-1.0-0 libcairo2 libexpat1 \
    fonts-liberation fonts-unifont fontconfig \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requisitos.txt .
RUN pip install --no-cache-dir -r requisitos.txt \
    && python -m playwright install chromium

COPY . .
RUN mkdir -p /data

ENTRYPOINT ["/usr/bin/tini", "--"]
EXPOSE 8080
CMD ["xvfb-run", "-a", "--server-args=-screen 0 1280x1024x24", "python", "-u", "app.py"]
