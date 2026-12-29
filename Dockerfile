FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SANDBOX_WORKSPACE=/workspace

RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg curl ca-certificates jq git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 agent

WORKDIR /srv/agent
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
RUN mkdir -p /workspace /srv/agent/data && chown -R agent:agent /workspace /srv/agent

USER agent
EXPOSE 8787
CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8787"]
