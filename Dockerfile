FROM python:3.12-slim
WORKDIR /opt/pulse
COPY pyproject.toml .
COPY proxy proxy
COPY evals evals
COPY scripts scripts
COPY demo_agent demo_agent
RUN pip install --no-cache-dir .
ENTRYPOINT ["mcp-pulse"]
CMD ["serve", "--host", "0.0.0.0", "--seed"]
