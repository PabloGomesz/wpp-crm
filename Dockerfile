FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN SECRET_KEY=build DEBUG=1 python manage.py collectstatic --noinput && useradd -r app && mkdir -p midia && chown app midia
USER app
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py criar_admin && exec gunicorn config.wsgi --bind 0.0.0.0:8000 --workers 2 --threads 64 --timeout 120 --graceful-timeout 8"]
