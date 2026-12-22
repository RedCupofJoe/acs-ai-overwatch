# syntax=docker/dockerfile:1
FROM registry.access.redhat.com/ubi9/python-312:latest

USER 0
ENV HOST=0.0.0.0
ENV PORT=8080
ENV PYTHONPATH=/opt/acs-agent
ENV PREDICTIVE_TRAIN_LOGS=/opt/predictive/fixtures/train.jsonl
ENV HOME=/opt/app-root

RUN mkdir -p /opt/acs-agent /opt/predictive/fixtures \
  && chown -R 1001:0 /opt/acs-agent /opt/predictive /opt/app-root

COPY agents/common/acs_agent /opt/acs-agent/acs_agent
COPY agents/predictive/fixtures /opt/predictive/fixtures
COPY agents/scripts/install-agent-runtime.sh /usr/local/bin/install-agent-runtime
COPY agents/scripts/agent-entrypoint.sh /usr/local/bin/agent-entrypoint
RUN chmod 0755 /usr/local/bin/install-agent-runtime /usr/local/bin/agent-entrypoint \
  && install-agent-runtime python3 \
  && chown -R 1001:0 /opt/acs-agent /opt/predictive

USER 1001
ENTRYPOINT ["/usr/local/bin/agent-entrypoint"]
CMD ["/opt/app-root/bin/python3", "-m", "acs_agent.predictive_mcp"]
