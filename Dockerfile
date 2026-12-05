# TáMarcado — imagem da aplicação (Item 1 da evolução, 05/12/2026).
# O deploy no servidor usa `docker compose up -d --build` (ver docker-compose.yml).
FROM python:3.12-slim

WORKDIR /app

# psycopg[binary] não precisa de compilador; sem build-essential mesmo.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY tests ./tests

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
