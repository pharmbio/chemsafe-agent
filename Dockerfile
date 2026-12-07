# ChemSafeAgent Docker Container
FROM python:3.12-slim

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    SERVER_HOST="0.0.0.0" \
    SERVER_PORT=7860

ENV USER=chemsafeagent
ENV HOME=/home/$USER

ENV PERSIST_ROOT=/home/$USER/app/persistence

ENV DATA_ROOT=${PERSIST_ROOT}/uploaded_data
ENV RESULTS_ROOT=${PERSIST_ROOT}/results
ENV MEMORY_ROOT=${PERSIST_ROOT}/memory
#more ENV key

RUN useradd -m -u 1000 $USER


# Install system dependencies including Java 11
RUN apt-get update && apt-get install -y \
    # Build tools and system utilities
    build-essential \
    gcc \
    g++ \
    git \
    curl \
    wget \
    unzip \
    # For some Python packages that might need compilation
    python3-dev \
    # Clean up
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR $HOME/app

# Create necessary directories
RUN mkdir -p ${PERSIST_ROOT}

# Copy requirements first for better caching
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir --pre deepchem==2.8.1.dev20260220202610

# Pre-fetch Chroma default embedding model to avoid runtime download delays
RUN python - <<'PY'
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

embedder = DefaultEmbeddingFunction()
embedder(["warmup"])  # triggers model download & caching
print("Chroma default embedding model cached during build.")
PY

# Copy the entire application
COPY . .

# Prepare persistent directories
RUN mkdir -p ${DATA_ROOT} ${RESULTS_ROOT} ${MEMORY_ROOT} \
    && chown -R $USER:$USER ${PERSIST_ROOT}

# Set proper permissions
RUN chmod +x models/CPSign/cpsign-2.0.0-fatjar.jar 2>/dev/null || true
RUN chmod -R 755 $HOME/app
RUN chown -R $USER:$USER $HOME

# Create a single volume mount for all persistent artifacts
VOLUME ["/home/chemsafeagent/app/persistence"]

# One port: the web pages and the JSON/event API
EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS http://localhost:${SERVER_PORT}/health || exit 1

# Default command
USER $USER

CMD ["python", "main.py"]
