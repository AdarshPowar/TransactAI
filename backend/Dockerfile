FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHON_DOTENV_DISABLED=1 \
    TRANSACTAI_ENV=production HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
    OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false \
    HF_HOME=/tmp/hf HOME=/tmp
COPY requirements-runtime.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements-runtime.txt && python -m pip check
# Keep encryption upgrades independent of the large, pinned CPU inference layer.
COPY requirements-crypto.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements-crypto.txt && python -m pip check
COPY models/classifier/ models/classifier/
COPY api/ api/
COPY core/ core/
COPY migrations/ migrations/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=6s --start-period=90s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=4).close()"]
CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
