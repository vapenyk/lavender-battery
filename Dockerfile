FROM python:3.13-alpine
WORKDIR /app
COPY app.py index.html ./
CMD ["python", "-u", "app.py"]
