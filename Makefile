.PHONY: lab lab-dry-run lab-converge path-d path-d-model predictive-artifacts check check-kustomize cluster-values cluster-admin-pre-gitops platform-prep cleanup-poc-repo helm-template helm-template-discovery check-prereqs check-policies test

# One command from a fresh cluster to "ready to choose Path A or Path B".
# Idempotent: re-run it after fixing anything it stops on.
lab:
	@chmod +x scripts/lab-up.sh
	@./scripts/lab-up.sh

# Show what the installer would do without writing to the cluster.
lab-dry-run:
	@chmod +x scripts/lab-up.sh
	@./scripts/lab-up.sh --dry-run

# Re-drive just the Argo CD convergence loop when a sync stalls.
lab-converge:
	@chmod +x scripts/lab-up.sh
	@./scripts/lab-up.sh --only converge

# Path D — the external-threat scenario. Deploys into test-range-ext, then
# checks the dependency that defines it: a predictive model must be present.
path-d:
	@chmod +x scripts/demo/path-d-preflight.sh
	oc apply -k gitops/argocd/overlays/demo-external
	@./scripts/demo/path-d-preflight.sh

# Load the committed reference model so Path D can run without a capture week.
path-d-model:
	@chmod +x scripts/demo/import-predictive-model.sh
	@./scripts/demo/import-predictive-model.sh

# Regenerate the reference model and the quorum score-window fixtures.
predictive-artifacts:
	@python3 scripts/generate-predictive-artifacts.py

# Check OpenShift cluster prerequisites (oc login required).
check-prereqs:
	@chmod +x scripts/check-prereqs.sh
	@./scripts/check-prereqs.sh

# Cluster-admin bootstrap before Argo CD (namespaces, ConfigMap, GitOps RBAC, discovery SA).
cluster-admin-pre-gitops:
	@chmod +x scripts/cluster-admin/*.sh
	@./scripts/cluster-admin/install-pre-gitops.sh

# AWS GPU MachineSet + NFD instance (vendored workshop configs/). Does not apply ClusterPolicy or DSC.
platform-prep:
	@chmod +x scripts/cluster-admin/*.sh
	@./scripts/cluster-admin/05-apply-platform-prep.sh

# Discover cluster.appsDomain, routes, and git remote from current oc login.
cluster-values:
	@chmod +x scripts/discover-cluster-values.sh
	@./scripts/discover-cluster-values.sh

# Reset GitOps overlays and remove local cluster-specific files (repo only; does not touch the cluster).
cleanup-poc-repo:
	@chmod +x scripts/cleanup-poc-repo.sh
	@./scripts/cleanup-poc-repo.sh

# Render main chart (optional values-cluster.yaml from make cluster-values).
helm-template:
	helm template acs-ai-overwatch gitops/helm/acs-ai-overwatch \
		-f gitops/helm/acs-ai-overwatch/values.yaml \
		-f gitops/helm/acs-ai-overwatch/values-poc.yaml \
		$(if $(wildcard gitops/helm/acs-ai-overwatch/values-cluster.yaml),-f gitops/helm/acs-ai-overwatch/values-cluster.yaml,)

helm-template-discovery:
	helm template discovery gitops/helm/acs-ai-overwatch-cluster-discovery

# Catch SecurityPolicy objects ACS Central would silently refuse. No cluster needed.
check-policies:
	@python3 scripts/check-acs-policies.py

# Build every kustomize root, so a broken overlay cannot reach main. No cluster needed.
check-kustomize:
	@chmod +x scripts/check-kustomize.sh
	@./scripts/check-kustomize.sh

# Everything that can be checked without a cluster.
check: test check-policies check-kustomize

# Quorum model, corpus, and probe-campaign unit tests. No cluster needed.
test:
	@cd agents/common && PYTHONPATH=. python3 -m unittest discover -s tests -t . -p 'test_*.py'
