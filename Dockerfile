FROM nvidia/cuda:12.4.0-runtime-ubuntu22.04

RUN apt-get update && apt-get install -y \
    python3.11 python3.11-dev curl \
    && rm -rf /var/lib/apt/lists/*

# Bootstrap pip for Python 3.11 specifically, then wire up aliases
RUN python3.11 -m ensurepip --upgrade \
    && update-alternatives --install /usr/bin/python python /usr/bin/python3.11 1 \
    && update-alternatives --install /usr/bin/pip pip /usr/local/bin/pip3.11 1

WORKDIR /app

COPY requirements.txt .
RUN python3.11 -m pip install --no-cache-dir -r requirements.txt
RUN python3.11 -m pip install --no-cache-dir vllm

COPY . .

RUN chmod +x start.sh

EXPOSE 8000 8080

CMD ["./start.sh"]
