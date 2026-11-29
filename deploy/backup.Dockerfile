# Imagem do job de backup: pg_dump + age (criptografia) + rclone (S3/R2/Backblaze).
FROM postgres:16-alpine
RUN apk add --no-cache age rclone
COPY backup.sh restore.sh /usr/local/bin/
RUN chmod 0555 /usr/local/bin/backup.sh /usr/local/bin/restore.sh
USER postgres
ENTRYPOINT ["/usr/local/bin/backup.sh"]
