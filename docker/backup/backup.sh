#!/usr/bin/env bash
# Encrypted, off-site backups of PostgreSQL and uploaded media.
#
#   backup.sh run      one backup now
#   backup.sh daemon   one backup every day at BACKUP_HOUR (local time, TZ)
#
# Each run: pg_dump (custom format) -> restore check into a scratch database -> age
# encryption with the PUBLIC key -> upload to daily/ (and monthly/ on the 1st) -> purge of
# daily/ copies older than BACKUP_RETENTION_DAYS -> status written to core_scheduledjobrun,
# so /sante/ and the admin show the last successful backup. The private key never lives on
# the server: only its owner can decrypt.
set -Eeuo pipefail

: "${PGHOST:?}" "${PGUSER:?}" "${PGPASSWORD:?}" "${PGDATABASE:?}"
: "${BACKUP_S3_BUCKET:?}" "${BACKUP_S3_ENDPOINT:?}" "${AWS_ACCESS_KEY_ID:?}" "${AWS_SECRET_ACCESS_KEY:?}"
: "${BACKUP_AGE_RECIPIENT:?Clé publique age (age1...) requise}"
[[ "$BACKUP_S3_ENDPOINT" != *ACCOUNT_ID* ]] || { echo "backup: BACKUP_S3_ENDPOINT contient encore ACCOUNT_ID, remplace-le par l'identifiant de compte Cloudflare" >&2; exit 1; }
BACKUP_PREFIX="${BACKUP_PREFIX:-weska-ink}"
BACKUP_HOUR="${BACKUP_HOUR:-3}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
MEDIA_DIR="${MEDIA_DIR:-/media}"
WORK_DIR="$(mktemp -d)"
export PGOPTIONS="${PGOPTIONS:--c client_min_messages=warning}"
trap 'rm -rf "$WORK_DIR"' EXIT

log() { printf '%s backup: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
s3() { aws --endpoint-url "$BACKUP_S3_ENDPOINT" "$@"; }
sql_literal() { printf "'%s'" "${1//\'/\'\'}"; }

record() {  # record <success:true|false> <message>
  local ok="$1" message
  message="$(sql_literal "${2:0:250}")"
  if [[ "$ok" == true ]]; then
    psql -v ON_ERROR_STOP=1 -q -c "INSERT INTO core_scheduledjobrun (name, last_started_at, last_finished_at, last_success_at, last_result, last_error, consecutive_failures, run_count)
      VALUES ('backup', now(), now(), now(), $message, '', 0, 1)
      ON CONFLICT (name) DO UPDATE SET last_finished_at = now(), last_success_at = now(), last_result = EXCLUDED.last_result,
      last_error = '', consecutive_failures = 0, run_count = core_scheduledjobrun.run_count + 1;" || log "statut non enregistré"
  else
    psql -v ON_ERROR_STOP=1 -q -c "INSERT INTO core_scheduledjobrun (name, last_started_at, last_finished_at, last_result, last_error, consecutive_failures, run_count)
      VALUES ('backup', now(), now(), '', $message, 1, 1)
      ON CONFLICT (name) DO UPDATE SET last_finished_at = now(), last_error = EXCLUDED.last_error,
      consecutive_failures = core_scheduledjobrun.consecutive_failures + 1, run_count = core_scheduledjobrun.run_count + 1;" || log "statut non enregistré"
  fi
}

verify_dump() {  # Restore the plain dump into a throw-away database: proves it is usable.
  local dump="$1" check_db="${PGDATABASE}_restore_check"
  psql -q -d postgres -c "DROP DATABASE IF EXISTS \"$check_db\";" -c "CREATE DATABASE \"$check_db\";"
  pg_restore --no-owner --no-privileges --exit-on-error -d "$check_db" "$dump"
  local tables
  tables="$(psql -At -d "$check_db" -c "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';")"
  psql -q -d postgres -c "DROP DATABASE \"$check_db\";"
  [[ "$tables" -gt 0 ]] || { log "la restauration de contrôle ne contient aucune table"; return 1; }
  echo "$tables"
}

run_backup() {
  local stamp day db_plain db_file media_file tables size
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  day="$(date +%d)"
  db_plain="$WORK_DIR/db-$stamp.dump"
  db_file="$WORK_DIR/db-$stamp.dump.age"
  media_file="$WORK_DIR/media-$stamp.tar.gz.age"

  log "dump PostgreSQL"
  pg_dump --format=custom --no-owner --no-privileges --file "$db_plain"
  tables="$(verify_dump "$db_plain")"
  age --encrypt --recipient "$BACKUP_AGE_RECIPIENT" --output "$db_file" "$db_plain"
  rm -f "$db_plain"

  log "archive des médias"
  tar -C "$MEDIA_DIR" -czf - . | age --encrypt --recipient "$BACKUP_AGE_RECIPIENT" --output "$media_file"

  log "envoi vers s3://$BACKUP_S3_BUCKET/$BACKUP_PREFIX/"
  for file in "$db_file" "$media_file"; do
    s3 s3 cp --only-show-errors "$file" "s3://$BACKUP_S3_BUCKET/$BACKUP_PREFIX/daily/$(basename "$file")"
    if [[ "$day" == "01" ]]; then
      # Monthly copies are never purged by this script: invoices must be kept 10 years.
      s3 s3 cp --only-show-errors "$file" "s3://$BACKUP_S3_BUCKET/$BACKUP_PREFIX/monthly/$(basename "$file")"
    fi
  done

  purge_old_daily
  size="$(du -h "$db_file" | cut -f1)"
  record true "base $size, $tables tables restaurées au contrôle, médias inclus ($stamp)"
  log "terminé ($stamp)"
}

purge_old_daily() {
  local cutoff keys
  cutoff="$(date -u -d "-${BACKUP_RETENTION_DAYS} days" +%Y-%m-%dT%H:%M:%S)"
  keys="$(s3 s3api list-objects-v2 --bucket "$BACKUP_S3_BUCKET" --prefix "$BACKUP_PREFIX/daily/" \
    --query "Contents[?LastModified<'$cutoff'].Key" --output text)"
  for key in $keys; do
    [[ "$key" == "None" ]] && continue
    log "suppression de $key (plus de $BACKUP_RETENTION_DAYS jours)"
    s3 s3 rm --only-show-errors "s3://$BACKUP_S3_BUCKET/$key"
  done
}

safe_run() {
  # Not "if ! run_backup": bash disables errexit inside a tested command, which would hide
  # every failing step. The subshell runs with errexit on and its status is read afterwards.
  local status
  set +e
  ( set -Eeuo pipefail; run_backup )
  status=$?
  set -e
  if (( status != 0 )); then
    log "ÉCHEC de la sauvegarde (code $status)"
    record false "La sauvegarde a échoué (code $status), voir les journaux du service backup."
    return "$status"
  fi
}

seconds_until_next_run() {
  local now target
  now="$(date +%s)"
  target="$(date -d "today ${BACKUP_HOUR}:00" +%s)"
  (( target <= now )) && target="$(date -d "tomorrow ${BACKUP_HOUR}:00" +%s)"
  echo $(( target - now ))
}

case "${1:-daemon}" in
  run) safe_run ;;
  daemon)
    log "planifiée chaque jour à ${BACKUP_HOUR}h (${TZ:-UTC})"
    while true; do
      sleep "$(seconds_until_next_run)" & wait $!
      # A separate process: under "safe_run || true" bash would ignore errexit in every step,
      # and a failed upload would still be recorded as a successful backup.
      bash "${BASH_SOURCE[0]}" run || true
    done ;;
  *) echo "usage: backup.sh run|daemon" >&2; exit 2 ;;
esac
