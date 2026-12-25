FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir fastapi uvicorn
WORKDIR /app
COPY api.py api_largo.py main.py render.py pulido.py guia_ia.py generar_guia.py render_largo.py ./
COPY largo/ ./largo/
ENV PROYECTOS=/data/proyectos SALIDA=/data/salida PLANTILLA=/data/plantilla \
    PROYECTOS_LARGOS=/data/proyectos_largos SALIDA_LARGOS=/data/salida_largos
EXPOSE 8123
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8123"]
