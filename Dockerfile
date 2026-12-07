FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py analysis.py data.py holidays.csv ./
COPY static/ static/
COPY templates/ templates/
RUN adduser --disabled-password --gecos "" retail
USER retail
ENV PORT=8080
CMD ["sh", "-c", "exec gunicorn 'app:create_app()' --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120"]
