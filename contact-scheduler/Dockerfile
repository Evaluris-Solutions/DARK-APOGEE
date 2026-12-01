FROM python:3.11-slim
WORKDIR /app
COPY shared/ /app/
COPY contact-scheduler/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY contact-scheduler/ /app/
EXPOSE 8099
CMD ["python", "-u", "app.py"]
