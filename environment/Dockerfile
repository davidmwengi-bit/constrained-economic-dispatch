
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY . /app

RUN pip install --no-cache-dir pytest

RUN chmod +x /app/solution/solve.sh
RUN chmod +x /app/tests/test.sh

CMD ["/app/solution/solve.sh"]