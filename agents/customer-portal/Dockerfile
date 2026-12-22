# syntax=docker/dockerfile:1
FROM registry.access.redhat.com/ubi9/python-312:latest

USER 0
ENV PORT=8080
ENV APP_VERSION=1.0.0
RUN mkdir -p /opt/portal && chown -R 1001:0 /opt/portal
COPY agents/customer-portal/server.py /opt/portal/server.py
USER 1001
CMD ["/opt/app-root/bin/python3", "/opt/portal/server.py"]
