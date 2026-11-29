FROM python:3.13.2-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd --create-home --uid 10001 reciclatia \
    && chown reciclatia:reciclatia /app

COPY --chown=reciclatia:reciclatia config.py main.py ./
COPY --chown=reciclatia:reciclatia api/ api/
COPY --chown=reciclatia:reciclatia src/ src/
COPY --chown=reciclatia:reciclatia data/raw/ data/raw/
COPY --chown=reciclatia:reciclatia assets/ assets/
COPY --chown=reciclatia:reciclatia output/chunks.json output/embeddings.json output/

USER reciclatia

RUN mkdir -p assets/.api_temporal \
    && chmod 700 assets/.api_temporal \
    && python main.py rag index --yes

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]
