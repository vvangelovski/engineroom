#!/bin/sh
# One fault, sent again and again. Every step is a process of its own, so only the database
# remembers anything. Run this in examples/inspections, after "migrate" and "demo".
set -eu
cd "$(dirname "$0")/.."

farm() {
    echo "\$ print_farm $*"
    "${PYTHON:-python}" manage.py print_farm "$@" 2>&1
}

# It's saved, and the answer gets lost.
if farm send print_farm/evt-1042.json --connection controller-a --at 2026-12-28T09:31:00Z --drop-ack
then exit 1; fi
farm status

# The device starts again, and sends what it has no answer for.
farm send print_farm/evt-1042.json --connection controller-a --at 2026-12-28T09:40:00Z
# The same id for another fault, and another device with this one's message.
farm send print_farm/evt-1042-changed.json --connection controller-a --at 2026-12-28T09:41:00Z
farm send print_farm/evt-1042.json --connection controller-b --at 2026-12-28T09:42:00Z
farm status

# It's fixed. Only then comes something that was seen before.
farm resolve 1 --resolution "Nozzle replaced" --at 2026-12-28T10:00:00Z
farm send print_farm/evt-1041-late.json --connection controller-a --at 2026-12-28T10:05:00Z
farm status

# The device is taken off the printer, and hears nothing about what it sent before.
farm revoke --connection controller-a
farm send print_farm/evt-1042.json --connection controller-a --at 2026-12-28T10:10:00Z
farm status
