FROM python:3.12-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tini build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requisitos.txt .
RUN pip install --no-cache-dir -r requisitos.txt

COPY . .
RUN mkdir -p /data

ENTRYPOINT ["/usr/bin/tini", "--"]
EXPOSE 8080
CMD ["python", "-u", "app.py"]
