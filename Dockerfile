# Browser-mode server (no desktop window). For the desktop app use the installers.
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg nodejs \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
ENV GUCCICLIPS_HOST=0.0.0.0 GUCCICLIPS_PORT=8765 GUCCICLIPS_NO_BROWSER=1
EXPOSE 8765
VOLUME /app/workspace
CMD ["python", "-m", "app", "--browser"]
