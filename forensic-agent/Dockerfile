FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY agent.py .
COPY identity.py .
COPY mcp_client.py .

EXPOSE 7860

CMD ["python", "app.py"]
