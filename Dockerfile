FROM docker.io/library/python:3.11-slim

WORKDIR /app
COPY main.py .
USER 65534

EXPOSE 9102
CMD ["python3", "main.py"]
