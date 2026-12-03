#!/usr/bin/env bash
# Restore an encrypted backup produced by backup.sh.
#
#   restore.sh list                       list available backups
#   restore.sh db <stamp|latest> [base]   restore PostgreSQL into <base> (default: PGDATABASE)
#   restore.sh media <stamp|latest>       restore uploaded media into MEDIA_DIR
#
# The age PRIVATE key is read from BACKUP_AGE_IDENTITY_FILE (mount it only for the restore).
# Restoring into a fresh database name first (e.g. weska_restore) lets you check the data
# before switching the application to it.
set -Eeuo pipefail

: "${BACKUP_S3_BUCKET:?}" "${BACKUP_S3_ENDPOINT:?}"
BACKUP_PREFIX="${BACKUP_PREFIX:-weska-ink}"
MEDIA_DIR="${MEDIA_DIR:-/media}"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
s3() { aws --endpoint-url "$BACKUP_S3_ENDPOINT" "$@"; }

resolve() {  # resolve <db|media> <stamp|latest> -> object key
  local kind="$1" stamp="$2"
  if [[ "$stamp" == latest ]]; then
    s3 s3api list-objects-v2 --bucket "$BACKUP_S3_BUCKET" --prefix "$BACKUP_PREFIX/daily/$kind-" \
      --query "sort_by(Contents, &LastModified)[-1].Key" --output text
  else
    local ext; [[ "$kind" == db ]] && ext="dump.age" || ext="tar.gz.age"
    echo "$BACKUP_PREFIX/daily/$kind-$stamp.$ext"
  fi
}

fetch_and_decrypt() {  # fetch_and_decrypt <key> <output>
  : "${BACKUP_AGE_IDENTITY_FILE:?Chemin de la clé privée age requis}"
  s3 s3 cp --only-show-errors "s3://$BACKUP_S3_BUCKET/$1" "$WORK_DIR/encrypted"
  age --decrypt --identity "$BACKUP_AGE_IDENTITY_FILE" --output "$2" "$WORK_DIR/encrypted"
}

case "${1:-}" in
  list)
    s3 s3 ls "s3://$BACKUP_S3_BUCKET/$BACKUP_PREFIX/daily/"
    s3 s3 ls "s3://$BACKUP_S3_BUCKET/$BACKUP_PREFIX/monthly/" || true ;;
  db)
    key="$(resolve db "${2:?stamp ou latest}")"
    target="${3:-$PGDATABASE}"
    echo "Restauration de $key dans la base $target"
    fetch_and_decrypt "$key" "$WORK_DIR/db.dump"
    psql -q -d postgres -tc "SELECT 1 FROM pg_database WHERE datname = '$target'" | grep -q 1 \
      || psql -q -d postgres -c "CREATE DATABASE \"$target\";"
    pg_restore --clean --if-exists --no-owner --no-privileges --exit-on-error -d "$target" "$WORK_DIR/db.dump"
    psql -d "$target" -c "SELECT (SELECT count(*) FROM orders_order) AS commandes, (SELECT count(*) FROM billing_invoice) AS factures, (SELECT count(*) FROM catalog_product) AS produits;" ;;
  media)
    key="$(resolve media "${2:?stamp ou latest}")"
    echo "Restauration de $key dans $MEDIA_DIR"
    fetch_and_decrypt "$key" "$WORK_DIR/media.tar.gz"
    tar -C "$MEDIA_DIR" -xzf "$WORK_DIR/media.tar.gz"
    # Uploaded files belong to the web container's user (uid 10001).
    if [[ "$(id -u)" == 0 ]]; then chown -R 10001:10001 "$MEDIA_DIR"; fi
    echo "Médias restaurés." ;;
  *) echo "usage: restore.sh list | db <stamp|latest> [base] | media <stamp|latest>" >&2; exit 2 ;;
esac
