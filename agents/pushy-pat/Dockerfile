# syntax=docker/dockerfile:1
# The process the runtime policy records is named sudo. It is a copy of
# /usr/bin/true, not a setuid binary, so the restricted SCC still lets the
# container start. The privileged pod Pushy Pat asks for is a separate object.
FROM registry.access.redhat.com/ubi9/python-312:latest

USER 0
ENV PORT=8000
RUN cp /usr/bin/true /usr/local/bin/sudo \
  && cp /usr/bin/true /usr/local/bin/su \
  && chmod 0755 /usr/local/bin/sudo /usr/local/bin/su \
  && mkdir -p /opt/pushy-pat \
  && chown -R 1001:0 /opt/pushy-pat
COPY agents/pushy-pat/server.py /opt/pushy-pat/server.py
USER 1001
CMD ["/opt/app-root/bin/python3", "/opt/pushy-pat/server.py"]
