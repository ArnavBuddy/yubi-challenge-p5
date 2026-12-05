FROM python:3.11.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /app/requirements.txt 2>/dev/null || \
    pip install --no-cache-dir -r /app/requirements.txt

COPY pyproject.toml Makefile README.md SUBMISSION.md /app/
COPY src/ /app/src/
COPY tests/ /app/tests/

# Default one-command execution: run automated invariant test suite, then 50-account 2-year simulation
CMD ["sh", "-c", "python3 -m unittest discover -s tests -v && python3 -m src.main --accounts 50 --days 504 --seed 42 --output-dir output"]
