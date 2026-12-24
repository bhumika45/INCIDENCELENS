FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 DB_PATH=/data/incidentlens.db

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY incidentlens ./incidentlens
COPY scripts ./scripts

RUN mkdir -p /data && useradd --create-home app && chown app /data
USER app

EXPOSE 8000
CMD ["uvicorn", "incidentlens.api:app", "--host", "0.0.0.0", "--port", "8000"]
