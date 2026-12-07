FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY workshop_line ./workshop_line
ENV PYTHONUNBUFFERED=1
CMD ["sh", "-c", "uvicorn workshop_line.server:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips='*'"]
