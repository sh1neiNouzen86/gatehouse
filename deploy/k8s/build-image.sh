#!/bin/sh
# Run the docker client inside dockerd's network namespace (DNS/egress work there); no Rancher settings or files are changed.
# The throwaway Docker config and the build log live in /tmp and are removed when the script ends.
cfg=/tmp/gh-dockercfg
log=/tmp/gh-build.log
trap 'rm -rf "$cfg" "$log"' EXIT
pid=$(ps -o pid,args | awk '/usr\/bin\/dockerd/ && !/awk/ {print $1; exit}')
echo "dockerd_pid=$pid"
[ -n "$pid" ] || exit 3
mkdir -p "$cfg" && echo '{}' > "$cfg/config.json"
cd /mnt/d/services/gatehouse/src || exit 2
nsenter -t "$pid" -n env PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin DOCKER_CONFIG="$cfg" \
  docker build -f deploy/k8s/Dockerfile -t gatehouse:local . > "$log" 2>&1
rc=$?
echo "build_rc=$rc"
tail -45 "$log"
exit $rc
