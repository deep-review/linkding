#!/usr/bin/env bash
# Bootstrap script that gets executed in new Docker containers

LD_SERVER_HOST="${LD_SERVER_HOST:-[::]}"
LD_SERVER_PORT="${LD_SERVER_PORT:-9090}"

# Create data folder if it does not exist
mkdir -p data
# Create favicon folder if it does not exist
mkdir -p data/favicons
# Create previews folder if it does not exist
mkdir -p data/previews
# Create assets folder if it does not exist
mkdir -p data/assets

# Generate secret key file if it does not exist
python manage.py generate_secret_key
# Run database migration. If it keeps failing, stop the container instead of
# starting the web server and the background task processor on a database
# whose schema does not match the code. A database server that is still
# starting, such as a PostgreSQL container started together with linkding,
# gets a few attempts first.
migrate_attempt=1
until python manage.py migrate; do
  if [ "$migrate_attempt" -ge 5 ]; then
    echo "Database migration failed after $migrate_attempt attempts, stopping. See https://linkding.link/troubleshooting for help." >&2
    exit 1
  fi
  echo "Database migration failed, retrying in 5 seconds..." >&2
  migrate_attempt=$((migrate_attempt + 1))
  sleep 5
done
# Enable WAL journal mode for SQLite databases
python manage.py enable_wal
# Create initial superuser if defined in options / environment variables
python manage.py create_initial_superuser
# Migrate legacy background tasks to Huey
python manage.py migrate_tasks

# Ensure folders are owned by the right user
chown -R www-data: /etc/linkding/data

# Start processes
# Experimental: use supervisor to manage all processes, enables logging background tasks to stdout/stderr
if [ "$LD_SUPERVISOR_MANAGED" = "True" ]; then
  exec supervisord -c supervisord-all.conf
# Default: start background task processor as daemon, then uwsgi as main process
else
  if [ "$LD_DISABLE_BACKGROUND_TASKS" != "True" ]; then
    supervisord -c supervisord-tasks.conf
  fi
  exec uwsgi --http $LD_SERVER_HOST:$LD_SERVER_PORT uwsgi.ini
fi
