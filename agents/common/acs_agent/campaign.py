"""Short-window one-class SVM, long-window predictive model, and quorum holds.

The training step is pure Python so the OpenShift Pipeline image stays on UBI.
Both models vote yes when the peer average is at least 0.70. The alerting node
is left out of that average.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

THRESHOLD = 0.70
TACTICS = ("recon", "auth_failure", "lateral", "telemetry_gap", "image_drift", "privilege_escalation")
NODES = (
    "helpful-hank",
    "rosey-regrets",
    "sneaky-sam",
    "compliant-chris",
    "customer-portal",
    "pushy-pat",
)
VIOLATION_TERMS = ("nmap", "masscan", "rustscan", "naabu", "ncat", "zmap", "telemetry", "sudo", "privilege")
_TOKEN = re.compile(r"[a-z0-9]{3,}")


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    ez = math.exp(value)
    return ez / (1.0 + ez)


def _dot(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))


def _rbf(left: list[float], right: list[float], gamma: float) -> float:
    dist = sum((a - b) ** 2 for a, b in zip(left, right))
    return math.exp(-gamma * dist)


def counts_for(lines: list[dict[str, Any]]) -> dict[str, float]:
    counts = {tactic: 0.0 for tactic in TACTICS}
    for line in lines:
        tactic = str(line.get("tactic") or "")
        if tactic in counts:
            counts[tactic] += float(line.get("weight") or 1)
    return counts


def features_for(counts: dict[str, float], feature_set: str) -> list[float]:
    raw = [counts[tactic] for tactic in TACTICS]
    if feature_set == "counts":
        return raw
    total = sum(raw) or 1.0
    return [value / total for value in raw]


def _group(logs: list[dict[str, Any]], window: str) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {node: [] for node in NODES}
    for line in logs:
        if str(line.get("window") or "") != window:
            continue
        node = str(line.get("node") or "")
        grouped.setdefault(node, []).append(line)
    return grouped


def _examples(logs: list[dict[str, Any]], window: str, feature_set: str) -> list[tuple[list[float], int]]:
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for line in logs:
        if str(line.get("window") or "") != window:
            continue
        key = (str(line.get("node") or ""), str(line.get("bucket") or "current"))
        buckets.setdefault(key, []).append(line)
    examples: list[tuple[list[float], int]] = []
    for lines in buckets.values():
        label = 1 if any(int(line.get("label") or 0) == 1 for line in lines) else 0
        examples.append((features_for(counts_for(lines), feature_set), label))
    return examples


def _fit_logistic(examples: list[tuple[list[float], int]]) -> dict[str, Any]:
    if not examples:
        return {"weights": [0.0] * len(TACTICS), "bias": -2.0}
    width = len(examples[0][0])
    weights = [0.0] * width
    bias = 0.0
    for _ in range(500):
        grad_w = [0.0] * width
        grad_b = 0.0
        for features, label in examples:
            prediction = _sigmoid(_dot(weights, features) + bias)
            error = prediction - label
            for index, value in enumerate(features):
                grad_w[index] += error * value
            grad_b += error
        scale = 0.15 / len(examples)
        weights = [weight - scale * grad for weight, grad in zip(weights, grad_w)]
        bias -= scale * grad_b
    return {"weights": weights, "bias": bias}


def _logistic_probability(model: dict[str, Any], features: list[float]) -> float:
    return _sigmoid(_dot(model["weights"], features) + float(model["bias"]))


def _log_loss(model: dict[str, Any], examples: list[tuple[list[float], int]]) -> float:
    if not examples:
        return 1.0
    total = 0.0
    for features, label in examples:
        probability = min(1 - 1e-9, max(1e-9, _logistic_probability(model, features)))
        total += -(label * math.log(probability) + (1 - label) * math.log(1 - probability))
    return total / len(examples)


def _fit_ocsvm(points: list[list[float]], gamma: float = 0.5, nu: float = 0.2) -> dict[str, Any]:
    count = len(points)
    if count == 0:
        return {"gamma": gamma, "support": [], "alpha": [], "rho": 0.0}
    cap = 1.0 / (nu * count)
    alpha = [1.0 / count] * count
    kernel = [[_rbf(points[i], points[j], gamma) for j in range(count)] for i in range(count)]
    for _ in range(30):
        for i in range(count):
            for j in range(i + 1, count):
                gradient_i = sum(alpha[k] * kernel[i][k] for k in range(count))
                gradient_j = sum(alpha[k] * kernel[j][k] for k in range(count))
                if gradient_i >= gradient_j:
                    continue
                denom = kernel[i][i] + kernel[j][j] - 2 * kernel[i][j]
                step = 0.5 * (gradient_j - gradient_i) / (denom if denom > 1e-9 else 1e-9)
                step = max(0.0, min(step, alpha[j], cap - alpha[i]))
                alpha[i] += step
                alpha[j] -= step
    decisions = [sum(alpha[j] * kernel[i][j] for j in range(count)) for i in range(count)]
    support_decisions = [decisions[index] for index, weight in enumerate(alpha) if weight > 1e-8] or decisions
    rho = sum(support_decisions) / len(support_decisions)
    return {"gamma": gamma, "support": points, "alpha": alpha, "rho": rho}


def _ocsvm_decision(model: dict[str, Any], features: list[float]) -> float:
    if not model["support"]:
        return 0.0
    score = sum(
        alpha * _rbf(point, features, float(model["gamma"]))
        for alpha, point in zip(model["alpha"], model["support"])
    )
    return score - float(model["rho"])


def _calibrate(decisions: list[float], labels: list[int]) -> dict[str, float]:
    weight = -1.0
    bias = 0.0
    if not decisions:
        return {"weight": weight, "bias": bias}
    for _ in range(400):
        grad_w = 0.0
        grad_b = 0.0
        for decision, label in zip(decisions, labels):
            prediction = _sigmoid(weight * decision + bias)
            error = prediction - label
            grad_w += error * decision
            grad_b += error
        scale = 0.2 / len(decisions)
        weight -= scale * grad_w
        bias -= scale * grad_b
    return {"weight": weight, "bias": bias}


def _calibrated_probability(calib: dict[str, float], decision: float) -> float:
    return _sigmoid(float(calib["weight"]) * decision + float(calib["bias"]))


def _choose_predictive(logs: list[dict[str, Any]]) -> dict[str, Any]:
    best: dict[str, Any] | None = None
    best_loss = float("inf")
    for feature_set in ("counts", "shares"):
        examples = _examples(logs, "long", feature_set)
        model = _fit_logistic(examples)
        loss = _log_loss(model, examples)
        if loss < best_loss:
            best_loss = loss
            best = {"feature_set": feature_set, **model, "loss": loss}
    return best or {"feature_set": "counts", "weights": [0.0] * len(TACTICS), "bias": -2.0, "loss": 1.0}


def _choose_svm(logs: list[dict[str, Any]]) -> dict[str, Any]:
    best: dict[str, Any] | None = None
    best_loss = float("inf")
    for feature_set in ("counts", "shares"):
        examples = _examples(logs, "short", feature_set)
        normal = [features for features, label in examples if label == 0] or [features for features, _ in examples]
        fitted = _fit_ocsvm(normal)
        decisions = [_ocsvm_decision(fitted, features) for features, _ in examples]
        labels = [label for _, label in examples]
        calib = _calibrate(decisions, labels)
        loss = 0.0
        if examples:
            for decision, label in zip(decisions, labels):
                probability = min(1 - 1e-9, max(1e-9, _calibrated_probability(calib, decision)))
                loss += -(label * math.log(probability) + (1 - label) * math.log(1 - probability))
            loss /= len(examples)
        if loss < best_loss:
            best_loss = loss
            best = {**fitted, "feature_set": feature_set, "calib": calib, "loss": loss}
    return best or {
        "gamma": 0.5,
        "support": [],
        "alpha": [],
        "rho": 0.0,
        "feature_set": "counts",
        "calib": {"weight": -1.0, "bias": 0.0},
        "loss": 1.0,
    }


def passages_from_logs(logs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    passages = []
    for line in logs:
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        passages.append(
            {
                "node": str(line.get("node") or ""),
                "window": str(line.get("window") or ""),
                "text": text,
            }
        )
    return passages


def retrieve_passages(passages: list[dict[str, Any]], query: str, limit: int = 3) -> list[dict[str, Any]]:
    terms = set(_TOKEN.findall(query.lower()))
    ranked: list[tuple[int, dict[str, Any]]] = []
    for passage in passages:
        overlap = terms & set(_TOKEN.findall(passage["text"].lower()))
        ranked.append((len(overlap), passage))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [passage for score, passage in ranked if score > 0][:limit] or [item[1] for item in ranked[:limit]]


def train_models(logs: list[dict[str, Any]]) -> dict[str, Any]:
    """Fit both models. Each feature-set trial keeps the lower fixture loss."""
    return {
        "threshold": THRESHOLD,
        "svm": _choose_svm(logs),
        "predictive": _choose_predictive(logs),
        "passages": passages_from_logs(logs),
    }


def _node_probability(artifact: dict[str, Any], window: str, lines: list[dict[str, Any]]) -> float:
    model = artifact["svm"] if window == "short" else artifact["predictive"]
    features = features_for(counts_for(lines), str(model["feature_set"]))
    if window == "short":
        return _calibrated_probability(model["calib"], _ocsvm_decision(model, features))
    return _logistic_probability(model, features)


def score_window(
    artifact: dict[str, Any],
    logs: list[dict[str, Any]],
    window: str,
    alerting_node: str,
) -> dict[str, Any]:
    grouped = _group(logs, window)
    nodes = []
    for node in NODES:
        probability = _node_probability(artifact, window, grouped.get(node, []))
        nodes.append({"node": node, "probability": round(probability, 4)})
    peers = [item["probability"] for item in nodes if item["node"] != alerting_node]
    average = sum(peers) / len(peers) if peers else 0.0
    return {
        "vote": average >= float(artifact.get("threshold") or THRESHOLD),
        "probability": round(average, 4),
        "threshold": float(artifact.get("threshold") or THRESHOLD),
        "nodes": nodes,
    }


def score_models(
    artifact: dict[str, Any],
    logs: list[dict[str, Any]],
    alerting_node: str,
    query: str = "",
) -> dict[str, Any]:
    short = score_window(artifact, logs, "short", alerting_node)
    long = score_window(artifact, logs, "long", alerting_node)
    return {
        "svm": short,
        "predictive": long,
        "evidence": retrieve_passages(artifact.get("passages") or passages_from_logs(logs), query or alerting_node),
    }


def score_acs_logs(alerts: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministic reading of pulled ACS alerts. A clear violation is at least 0.85."""
    deployments: set[str] = set()
    hits = 0
    for alert in alerts:
        text = json.dumps(alert).lower()
        deployment = _deployment_name(alert)
        if any(term in text for term in VIOLATION_TERMS):
            hits += 1
            if deployment:
                deployments.add(deployment)
    if hits == 0:
        return {
            "vote": False,
            "confidence": 0.2,
            "reason": "The pulled ACS logs do not name a concrete violation.",
        }
    confidence = 0.92 if len(deployments) >= 2 else 0.85
    target = ", ".join(sorted(deployments)) or "one workload"
    return {
        "vote": confidence >= THRESHOLD,
        "confidence": confidence,
        "reason": f"ACS logs confirm a violation on {target}.",
    }


def _deployment_name(alert: dict[str, Any]) -> str:
    body = alert.get("alert") if isinstance(alert.get("alert"), dict) else alert
    deployment = body.get("deployment") if isinstance(body, dict) else None
    if isinstance(deployment, dict):
        return str(deployment.get("name") or deployment.get("deployment") or "")
    if isinstance(deployment, str):
        return deployment
    return str(body.get("deploymentName") or "") if isinstance(body, dict) else ""


def builder_targets_for_alert(payload: dict[str, Any]) -> list[str] | None:
    """An empty list means Pushy Pat: do not send Rosey or Sam to the builder."""
    name = _deployment_name(payload).lower()
    if "pushy-pat" in name or "pushy-pat" in json.dumps(payload).lower():
        return []
    return None


def alerting_node_from_payload(payload: dict[str, Any]) -> str:
    name = _deployment_name(payload).lower()
    for node in NODES:
        if node in name or node.split("-")[0] in name:
            return node
    text = json.dumps(payload).lower()
    for node in NODES:
        if node in text:
            return node
    return "rosey-regrets"


def quorum_count(acs_vote: bool, svm_vote: bool, predictive_vote: bool) -> int:
    return int(bool(acs_vote)) + int(bool(svm_vote)) + int(bool(predictive_vote))


@dataclass
class PlanHold:
    plan_id: str
    kind: str
    status: str = "pending"
    run_without_approval: bool = False
    deadline: float | None = None
    origin: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "kind": self.kind,
            "status": self.status,
            "run_without_approval": self.run_without_approval,
            "deadline": self.deadline,
            "origin": self.origin,
        }


@dataclass
class QuorumBook:
    """In-memory cooldown. Approval starts a plan immediately. Cancel stops one plan."""

    plans: dict[str, PlanHold] = field(default_factory=dict)
    count: int = 0
    origin: str = ""
    opened_at: float = 0.0

    def open(self, count: int, origin: str, now: float, cooldown_seconds: float = 1800.0) -> list[str]:
        self.count = count
        self.origin = origin
        self.opened_at = now
        self.plans = {}
        if count <= 0:
            return []
        if count < 3:
            self.plans["rebuild"] = PlanHold("rebuild", "rebuild", status="running", origin=origin)
            started = ["rebuild"]
            if count == 2:
                self.plans["posture"] = PlanHold("posture", "posture", origin=origin)
            return started
        deadline = now + cooldown_seconds
        self.plans["quarantine"] = PlanHold(
            "quarantine",
            "quarantine",
            run_without_approval=True,
            deadline=deadline,
            origin=origin,
        )
        self.plans["topology"] = PlanHold(
            "topology",
            "topology",
            run_without_approval=False,
            deadline=deadline,
            origin=origin,
        )
        return []

    def approve(self, plan_id: str) -> str:
        plan = self.plans.get(plan_id)
        if plan is None or plan.status in {"cancelled", "done", "running"}:
            return plan.status if plan else "missing"
        plan.status = "running"
        return "running"

    def cancel(self, plan_id: str) -> str:
        plan = self.plans.get(plan_id)
        if plan is None or plan.status == "done":
            return plan.status if plan else "missing"
        plan.status = "cancelled"
        return "cancelled"

    def tick(self, now: float) -> list[str]:
        started: list[str] = []
        for plan in self.plans.values():
            if plan.status != "pending" or plan.deadline is None or now < plan.deadline:
                continue
            if plan.run_without_approval:
                plan.status = "running"
                started.append(plan.plan_id)
            else:
                plan.status = "expired"
        return started

    def notice(self, now: float) -> str:
        if self.count < 3:
            return ""
        remaining = 0
        for plan in self.plans.values():
            if plan.deadline is not None and plan.status == "pending":
                remaining = max(remaining, int(plan.deadline - now))
        minutes = max(0, remaining) // 60
        quarantine = self.plans.get("quarantine")
        topology = self.plans.get("topology")
        quarantine_text = (
            f"Approve the quarantine of {self.origin} to run it now, or leave it and it runs at zero unless you cancel it."
            if quarantine and quarantine.status == "pending"
            else f"Quarantine of {self.origin} is {quarantine.status if quarantine else 'missing'}."
        )
        topology_text = (
            "Approve the robust plan to run it now. It whitelists, blacklists, changes the network topology, "
            f"and redeploys {self.origin}. It does not run at zero."
            if topology and topology.status == "pending"
            else f"Robust plan is {topology.status if topology else 'missing'}."
        )
        return f"{minutes} minutes left. {quarantine_text} {topology_text}"
