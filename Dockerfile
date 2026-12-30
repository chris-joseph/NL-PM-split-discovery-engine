FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY engine_app.py ./
COPY config/ config/
COPY src/ src/
COPY web/ web/
COPY site_data/ data/engine/
RUN useradd --uid 10001 --no-create-home app
USER app
ENV HOST=0.0.0.0 PORT=8080 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8080
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=5)"
CMD ["python", "engine_app.py"]
