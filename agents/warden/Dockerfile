# syntax=docker/dockerfile:1
FROM registry.access.redhat.com/ubi9/python-312:latest

USER 0
ENV HOST=0.0.0.0
ENV PORT=8080
ENV PYTHONPATH=/opt/acs-agent
ENV HOME=/opt/app-root
ENV ANSIBLE_CONFIG=/opt/warden/ansible.cfg

RUN mkdir -p /opt/acs-agent /opt/warden/playbooks \
  && chown -R 1001:0 /opt/acs-agent /opt/warden /opt/app-root

COPY agents/common/acs_agent /opt/acs-agent/acs_agent
COPY agents/warden/playbooks /opt/warden/playbooks
COPY agents/warden/system_prompt.txt /etc/acs-agent/system_prompt.txt
COPY agents/scripts/install-agent-runtime.sh /usr/local/bin/install-agent-runtime
COPY agents/scripts/agent-entrypoint.sh /usr/local/bin/agent-entrypoint
RUN chmod 0755 /usr/local/bin/install-agent-runtime /usr/local/bin/agent-entrypoint \
  && printf '[defaults]\nhost_key_checking = False\n' > /opt/warden/ansible.cfg \
  && install-agent-runtime python3 \
  && /opt/app-root/bin/python3 -m pip install --no-cache-dir 'ansible-core>=2.16' kubernetes \
  && ANSIBLE_COLLECTIONS_PATH=/opt/warden/collections /opt/app-root/bin/ansible-galaxy collection install --collections-path /opt/warden/collections kubernetes.core \
  && chown -R 1001:0 /opt/acs-agent /opt/warden /opt/app-root

ENV ANSIBLE_COLLECTIONS_PATH=/opt/warden/collections
USER 1001
ENTRYPOINT ["/usr/local/bin/agent-entrypoint"]
CMD ["/opt/app-root/bin/python3", "-m", "acs_agent.warden"]
