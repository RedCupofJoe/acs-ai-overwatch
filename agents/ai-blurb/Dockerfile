# syntax=docker/dockerfile:1
FROM registry.access.redhat.com/ubi9/python-312:latest

USER 0
ENV PORT=8080
RUN mkdir -p /opt/ai-blurb && chown -R 1001:0 /opt/ai-blurb
COPY agents/ai-blurb/server.py /opt/ai-blurb/server.py
USER 1001
CMD ["/opt/app-root/bin/python3", "/opt/ai-blurb/server.py"]
