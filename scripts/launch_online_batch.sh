#!/usr/bin/env bash
# Launch the online validation batch in 6 shards across GPU 4/5/6.
# usage: launch_online.sh <tag> <extra run_allsuite_online.py args...>
set -u
cd /home/ubuntu/whj/workspace/libero-rollback || exit 1
tag="$1"; shift
extra="$*"
mkdir -p "runs/2026-12-11-allsuite-online-$tag"
for i in 0 1 2 3 4 5; do
  if [ $((i % 2)) -eq 0 ]; then gpu=4; else gpu=5; fi
  tmux new-session -d -s "online-${tag}-${i}" "cd /home/ubuntu/whj/workspace/libero-rollback && python3 scripts/run_allsuite_online.py --gpu $gpu --shard $i --shards 6 --row 47 --checkpoint runs/2026-12-11-allsuite-atoms-v3/camera_atoms.pt --run-dir runs/2026-12-11-allsuite-online-$tag $extra > runs/2026-12-11-allsuite-online-$tag/shard-$i.out 2>&1"
done
sleep 2
tmux ls | grep "online-${tag}" | wc -l
