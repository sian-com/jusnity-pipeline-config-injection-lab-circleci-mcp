FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd -r ciuser && useradd -r -g ciuser -s /sbin/nologin ciuser

WORKDIR /srv/ci
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY store.py normalize.py app.py cidmin.py ./
RUN mkdir -p /data && chown ciuser:ciuser /data

USER ciuser
EXPOSE 8080
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
