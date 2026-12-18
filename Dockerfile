# Image des Moduls RestaurantInTown. Die Test-Runner und die Attrappe nutzen es ebenfalls
# (gleiche Python- und Paketversionen). Ihr Code wird dabei nur als Volume eingehängt.
# Der HERE-Schlüssel ist nicht im Image: here.env steht in .dockerignore und kommt nur zur Laufzeit.
FROM python:3.12.7-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY modul/ ./modul/

EXPOSE 8000
# Exec-Form: uvicorn ist PID 1 und bekommt SIGTERM direkt (Aktion 0.8 Beenden angefordert)
CMD ["uvicorn", "modul.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
