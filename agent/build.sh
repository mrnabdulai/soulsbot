#!/usr/bin/env bash
# Builds agent.elf. Needs ps5-payload-dev/sdk (a version that supports your firmware) and a checkout of griches/PS5_DevLoop:
#   PS5_PAYLOAD_SDK=/path/to/sdk DEVLOOP=/path/to/PS5_DevLoop ./build.sh
set -e
: "${PS5_PAYLOAD_SDK:?set it to the PS5 payload SDK}" "${DEVLOOP:?set it to a checkout of github.com/griches/PS5_DevLoop}"
cd "$(dirname "$0")"
"$PS5_PAYLOAD_SDK/bin/prospero-clang" -std=gnu11 -O2 -Wall -Wextra -I"$DEVLOOP/payload" -o agent.elf agent.c -lScePad -lSceUserService -lpthread
echo built agent/agent.elf
