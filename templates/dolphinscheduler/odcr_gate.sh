#!/bin/sh
# Apache DolphinScheduler: paste into a Shell task between the load and transform tasks.
# ${batch_id} is a DolphinScheduler parameter (e.g. ${system.biz.date}). The task fails when the contract is broken.
#
# Workers with Python:   pip install odcr-postgres   (once per worker)
# Workers with Docker:   replace "odcr" below with
#   docker run --rm -v /opt/odcr/project:/work --env-file /opt/odcr/.env ghcr.io/sulfibashy/odcr odcr
set -e
cd /opt/odcr/project
export ODCR_ENV=prod
odcr run --contract-id orders --batch-id "${batch_id}" --where "load_id = '${batch_id}'"
