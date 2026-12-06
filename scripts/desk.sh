#!/bin/bash
# Reachy Field Desk: start/stop any mode, see his startup checks and his camera, at http://127.0.0.1:8790
#   ./scripts/desk.sh      (leave this window open; Ctrl+C closes the desk, not Reachy)
cd "$(dirname "$0")/.."
(sleep 1.5; open http://127.0.0.1:8790) &
exec .venv/bin/python -m greeter.desk
