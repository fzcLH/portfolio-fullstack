FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY frontend/ frontend/
ENV PORT=8000
EXPOSE 8000
# DATA_DIR may point at persistent storage on hosts that support it.
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT} --app-dir backend"]
