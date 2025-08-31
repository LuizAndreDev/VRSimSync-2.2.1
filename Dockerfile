FROM python:3.12-slim

WORKDIR /app

COPY . /app

RUN pip install --progress-bar off --no-cache-dir --no-compile --disable-pip-version-check -r requirements.txt

RUN mkdir -p /app/volumes/logs

VOLUME ["/app/volumes"]

CMD ["python", "main.py"]
