FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY deploy_toolbox.py .

ENTRYPOINT ["python", "/app/deploy_toolbox.py"]
