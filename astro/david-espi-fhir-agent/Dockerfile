# Build context is the repository root (see astropods.yml), so paths below are relative to it.
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY astro/david-espi-fhir-agent/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

RUN adduser --disabled-password --uid 1000 agent

# The shared lab code, and the Astro entrypoint.
COPY core/ ./core/
COPY astro/david-espi-fhir-agent/agent/ ./agent/

USER agent
CMD ["python", "-m", "agent.main"]
