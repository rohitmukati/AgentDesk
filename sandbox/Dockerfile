# The image the agent's code runs in. Build once:   docker build -t agentdesk-sandbox sandbox/
# It holds common data/document libraries plus web-API and agent libraries (fastapi, pytest, langgraph); the container has no internet, so nothing can be pip-installed at run time.
FROM python:3.12-slim
RUN pip install --no-cache-dir numpy pandas matplotlib openpyxl python-pptx python-docx pillow \
    fastapi httpx pytest uvicorn sqlalchemy pyjwt langgraph langchain-core
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MPLBACKEND=Agg
WORKDIR /workspace
