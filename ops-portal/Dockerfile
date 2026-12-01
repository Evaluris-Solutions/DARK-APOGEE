FROM python:3.11-slim
WORKDIR /app
COPY ops-portal/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY ops-portal/ /app/
EXPOSE 8090
CMD ["python", "-u", "app.py"]
