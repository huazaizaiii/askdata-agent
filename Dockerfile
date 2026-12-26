FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home askdata && mkdir data && chown askdata:askdata data
COPY src src
COPY public public
USER askdata
ENV PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 HOST=0.0.0.0 PORT=47321
EXPOSE 47321
HEALTHCHECK --interval=30s --timeout=5s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:47321/healthz',timeout=3)"]
CMD ["python","-m","askdata"]
