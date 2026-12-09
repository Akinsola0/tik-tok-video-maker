FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg nodejs \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
ENV CLIPSHIFT_HOST=0.0.0.0 CLIPSHIFT_PORT=8765 CLIPSHIFT_NO_BROWSER=1
EXPOSE 8765
VOLUME /app/workspace
CMD ["python", "-m", "app"]
