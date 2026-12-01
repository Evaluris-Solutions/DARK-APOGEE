FROM python:3.11-slim
WORKDIR /app
COPY shared/ /app/
COPY satellite/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY satellite/ /app/
CMD ["python", "-u", "main.py"]
