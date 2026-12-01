FROM python:3.12-slim-bookworm
WORKDIR /app
COPY homelab /app/homelab
COPY web /app/web
COPY branding.json /app/branding.json
USER 65534:65534
EXPOSE 8787
CMD ["python", "-m", "homelab.server", "--demo", "--bind", "0.0.0.0"]
