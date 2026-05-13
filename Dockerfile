FROM python:3.11-slim

WORKDIR /app

ARG GITLAB_TOKEN
ARG CHATBOT_COMMON_PROJECT_ID

COPY requirements.txt .
RUN pip install --no-cache-dir \
    --extra-index-url "https://gitlab-ci-token:${GITLAB_TOKEN}@gitlab.com/api/v4/projects/${CHATBOT_COMMON_PROJECT_ID}/packages/pypi/simple" \
    -r requirements.txt

COPY . .

CMD ["uvicorn", "index:app", "--host", "0.0.0.0", "--port", "8002", "--root-path", "/api/bots"]
