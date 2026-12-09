#!/usr/bin/env bash
# AutoLearning local database setup (run INSIDE WSL Ubuntu as root, no Windows admin needed).
# Installs PostgreSQL 16 + Redis, creates the autolearning DB, and installs the
# `autolearning-db` keep-alive helper used by run-local.ps1.
#
# Usage (from Windows PowerShell):
#   wsl -d Ubuntu -u root bash /mnt/d/.../AutoLearning/deploy/wsl-db-setup.sh
set -e
export DEBIAN_FRONTEND=noninteractive

echo "=== apt update + install postgresql redis-server ==="
apt-get update -y >/tmp/ae_apt.log 2>&1 || true
apt-get install -y postgresql redis-server >>/tmp/ae_apt.log 2>&1

PGVER=$(ls /etc/postgresql | sort -V | tail -1)
echo "PGVER=$PGVER"
pg_ctlcluster "$PGVER" main start 2>/dev/null || service postgresql start || true
sleep 2

su - postgres -c "psql -tAc \"SELECT 1 FROM pg_roles WHERE rolname='autolearning'\"" | grep -q 1 \
  || su - postgres -c "psql -c \"CREATE ROLE autolearning LOGIN PASSWORD 'autolearning';\""
su - postgres -c "psql -tAc \"SELECT 1 FROM pg_database WHERE datname='autolearning'\"" | grep -q 1 \
  || su - postgres -c "psql -c \"CREATE DATABASE autolearning OWNER autolearning;\""

PGDIR=/etc/postgresql/$PGVER/main
sed -i "s/^#\?listen_addresses.*/listen_addresses = '*'/" "$PGDIR/postgresql.conf"
grep -q "^listen_addresses" "$PGDIR/postgresql.conf" || echo "listen_addresses = '*'" >> "$PGDIR/postgresql.conf"
grep -q "host all all 0.0.0.0/0" "$PGDIR/pg_hba.conf" || echo "host all all 0.0.0.0/0 scram-sha-256" >> "$PGDIR/pg_hba.conf"
pg_ctlcluster "$PGVER" main restart
sleep 2

RC=/etc/redis/redis.conf
sed -i 's/^protected-mode yes/protected-mode no/' "$RC"
sed -i 's/^bind 127.0.0.1.*/bind 0.0.0.0/' "$RC"
grep -q "^bind 0.0.0.0" "$RC" || echo "bind 0.0.0.0" >> "$RC"
grep -q "^protected-mode no" "$RC" || echo "protected-mode no" >> "$RC"
redis-server "$RC" --daemonize yes || true

# Install keep-alive helper used by run-local.ps1
cat > /usr/local/bin/autolearning-db <<'HELPER'
#!/bin/bash
pg_ctlcluster 16 main start 2>/dev/null || service postgresql start 2>/dev/null || true
redis-server /etc/redis/redis.conf --daemonize yes 2>/dev/null || true
echo "AutoLearning DB up: PostgreSQL 16 (5432) + Redis (6379). Keep this window open."
sleep infinity
HELPER
chmod +x /usr/local/bin/autolearning-db

echo "--- verify ---"
PGPASSWORD=autolearning psql -h 127.0.0.1 -U autolearning -d autolearning -tAc "select 'PG_OK'" || echo "PG_CONNECT_FAIL"
redis-cli ping || echo "REDIS_FAIL"
echo "SETUP_DONE"
