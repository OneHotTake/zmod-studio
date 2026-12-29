#!/bin/bash
set -eu
ninja -C native -j7 -k 6 > compile.log 2>&1 || { grep -E 'FAILED:|error:|ninja: ' compile.log|cut -c1-210|head -18;exit 1; }
