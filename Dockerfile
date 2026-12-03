FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY . .
RUN pip install --no-cache-dir -e . --no-deps && scms build-ontology-db --offline && python -m pytest && scms replay
ENTRYPOINT ["scms"]
