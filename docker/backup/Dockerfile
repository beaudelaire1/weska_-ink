# Backup sidecar: pg_dump/pg_restore of the same major version as the database, age for
# encryption, AWS CLI for any S3-compatible object storage (Cloudflare R2, OVHcloud, AWS...).
FROM postgres:17-alpine
RUN apk add --no-cache bash coreutils age aws-cli tzdata
COPY docker/backup/backup.sh docker/backup/restore.sh /usr/local/bin/
RUN chmod 0755 /usr/local/bin/backup.sh /usr/local/bin/restore.sh
ENV AWS_REQUEST_CHECKSUM_CALCULATION=when_required \
    AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
USER postgres
ENTRYPOINT ["/usr/local/bin/backup.sh"]
CMD ["daemon"]
