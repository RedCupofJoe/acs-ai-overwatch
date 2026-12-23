#!/usr/bin/env bash
# Build every kustomize root in the repository.
#
#   make check-kustomize
#
# A kustomize root only gets exercised when somebody runs the exact entry
# command for that path, so a broken root can sit on main indefinitely. That
# is what happened with a duplicated `ignoreDifferences` key: `oc apply -k`
# failed for Path A and both Path B stages, while `make lab` kept working
# because it uses the one root that still built.
#
# Roots are discovered, not listed, so a new overlay is covered the day it
# lands rather than the day someone remembers to add it here.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}" || exit 1

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  RED=$'\033[31m'; GREEN=$'\033[32m'; DIM=$'\033[2m'; OFF=$'\033[0m'
else
  RED=''; GREEN=''; DIM=''; OFF=''
fi

# Prefer standalone kustomize; fall back to the one embedded in oc/kubectl.
if command -v kustomize >/dev/null 2>&1; then
  BUILD=(kustomize build)
elif command -v oc >/dev/null 2>&1; then
  BUILD=(oc kustomize)
elif command -v kubectl >/dev/null 2>&1; then
  BUILD=(kubectl kustomize)
else
  echo "Need one of: kustomize, oc, kubectl" >&2
  exit 1
fi
echo "${DIM}using: ${BUILD[*]}${OFF}"

failures=0
checked=0
while IFS= read -r kfile; do
  dir="$(dirname "${kfile}")"
  checked=$(( checked + 1 ))
  if err="$("${BUILD[@]}" "${dir}" 2>&1 >/dev/null)"; then
    # A root that builds but emits nothing is almost always a mistake.
    count="$("${BUILD[@]}" "${dir}" 2>/dev/null | grep -c '^kind:')"
    printf '  %sok%s    %-46s %s object(s)\n' "${GREEN}" "${OFF}" "${dir}" "${count}"
  else
    printf '  %sFAIL%s  %s\n' "${RED}" "${OFF}" "${dir}"
    printf '        %s\n' "${err}" | head -4
    failures=$(( failures + 1 ))
  fi
  # scripts/baseline is a template that cleanup-poc-repo.sh copies into
  # gitops/argocd/. Its relative paths only resolve at the destination, so it
  # is deliberately not buildable in place.
done < <(find . -name kustomization.yaml \
  -not -path './.git/*' \
  -not -path './.venv-chris/*' \
  -not -path './scripts/baseline/*' | sort)

echo
if [ "${failures}" -gt 0 ]; then
  echo "${failures} of ${checked} kustomize root(s) do not build."
  echo "Anything applied with 'oc apply -k' against those paths will fail the same way."
  exit 1
fi
echo "All ${checked} kustomize roots build."
