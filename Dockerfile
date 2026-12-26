FROM python:3.12-slim
WORKDIR /app
COPY . .
RUN python3 -m pip install --no-cache-dir -r requirements.txt
ENV PORT=8000
EXPOSE 8000
CMD ["python3", "app.py"]
