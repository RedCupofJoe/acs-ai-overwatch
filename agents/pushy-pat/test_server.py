"""Pushy Pat pod spec stays a lab no-op."""

from __future__ import annotations

import unittest

from server import escalation_pod, log_line


class PushyPatTests(unittest.TestCase):
    def test_pod_is_privileged_without_host_access(self) -> None:
        pod = escalation_pod("esc-alice-1-abcd", "payroll-batch")
        spec = pod["spec"]
        self.assertNotIn("hostPath", spec)
        self.assertNotIn("hostPID", spec)
        self.assertNotIn("hostNetwork", spec)
        container = spec["containers"][0]
        self.assertTrue(container["securityContext"]["privileged"])
        self.assertTrue(container["securityContext"]["allowPrivilegeEscalation"])
        self.assertEqual(pod["metadata"]["labels"]["acs-ai-overwatch.io/escalation"], "attempt")

    def test_log_line_is_a_short_window_escalation(self) -> None:
        line = log_line("alice", "payroll-batch", "denied:403")
        self.assertEqual(line["node"], "pushy-pat")
        self.assertEqual(line["window"], "short")
        self.assertEqual(line["tactic"], "privilege_escalation")
        self.assertEqual(line["weight"], 4)
