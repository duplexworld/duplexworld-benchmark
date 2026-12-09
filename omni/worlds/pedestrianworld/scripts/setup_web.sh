#!/usr/bin/env bash
# Set up the 3D city once (and after any change under web/src or web/public): its libraries, the headless
# Chromium the browser tests and shot tools draw with, and the built page tools/serve.mjs serves.
#scripts/setup_web.sh
set -euo pipefail
cd "$(dirname "$0")/../web"
npm ci
npx playwright install chromium
npx vite build
