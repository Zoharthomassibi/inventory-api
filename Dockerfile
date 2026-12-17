FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Tell Python to look for modules in /app
ENV PYTHONPATH=/app

EXPOSE 8000

CMD ["/bin/sh", "-c", "python seed.py || true && uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
