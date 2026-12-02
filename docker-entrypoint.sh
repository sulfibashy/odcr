#!/bin/sh
# All of these work:
#   docker run IMAGE odcr run ...       docker run IMAGE run ...       docker run IMAGE --version
#   docker run IMAGE sh -c "..."        and schedulers that pass their own command (/bin/sh -c ..., tail -f ...)
set -e
if [ "$#" -eq 0 ]; then
  exec odcr --help
fi
case "$1" in
  odcr) shift; exec odcr "$@" ;;
  -*|init|destroy|secret|adapters|doctor|seed|generate|lint|contracts|meta-init|run|watch|reconcile|checkpoint|trace|history|diff)
    exec odcr "$@" ;;
esac
if command -v "$1" >/dev/null 2>&1; then
  exec "$@"
fi
exec odcr "$@"
