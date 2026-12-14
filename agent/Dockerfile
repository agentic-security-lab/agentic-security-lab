FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY agent.py .
COPY update_approval.py .
COPY telemetry.py .

# Chosen by the pipeline when this image is built. true pauses update_customer.
ARG UPDATE_CUSTOMER_APPROVAL_ENABLED=true
ENV UPDATE_CUSTOMER_APPROVAL_ENABLED=${UPDATE_CUSTOMER_APPROVAL_ENABLED}

EXPOSE 7860

CMD ["python", "app.py"]