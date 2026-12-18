# Build context is the repository root (see astropods.yml), so paths below are relative to it.
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY astro/david-espi-fhir-agent/ingestion/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

RUN adduser --disabled-password --uid 1000 agent

COPY core/ ./core/
COPY astro/david-espi-fhir-agent/ingestion/ ./ingestion/

USER agent
CMD ["python", "-m", "ingestion.sync_spec"]
