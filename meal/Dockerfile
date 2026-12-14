FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Shanghai
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && groupadd -g 10001 meal && useradd -u 10001 -g 10001 -M meal && mkdir -p /app/data && chown -R meal:meal /app
COPY --chown=meal:meal . .
USER meal
EXPOSE 8087
CMD ["gunicorn","--bind","0.0.0.0:8087","--preload","--workers","2","--threads","2","--timeout","45","--access-logfile","-","--error-logfile","-","app:create_app()"]
