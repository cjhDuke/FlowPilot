# Executed only by wsl_fixture.py after unshare. No project data accepted.
set -euo pipefail
[[ $(id -u) = 0 && $1 =~ ^[a-f0-9]{32}$ && $2 =~ ^(normal|abort)$ ]]
[[ $(awk 'NR == 1 {print $2}' /proc/self/uid_map) != 0 ]]
mount --make-rprivate /
mount -t tmpfs -o size=512m,nosuid,nodev tmpfs /tmp
root=/tmp/guest
mkdir -p "$root"/{dev,proc,input,work,bin,lib,lib64,usr/lib,usr/bin,tmp}
if [[ $3 == cli ]]; then
  cp -- ./codex "$root/bin/codex"
  echo "09896056e5ecc23fa753f5bc300cdde6bf0226f5d09aa2fe9f3e7271bfc72d5e  $root/bin/codex" | sha256sum --check --status
  chmod 555 "$root/bin/codex"
fi
mkdir /tmp/repository
cd /tmp/repository
git -c init.templateDir= init -q
printf 'print("approved fixture")\n' > example.py
printf 'not selected\n' > outside.txt
git add example.py outside.txt
git -c user.name=Fixture -c user.email=test@example.invalid commit -qm fixture
printf 'uncommitted\n' > example.py
mount -t tmpfs -o size=64k tmpfs "$root/input"
git show HEAD:example.py > "$root/input/example.py"
mount -o remount,bind,ro,nosuid,nodev,noexec,relatime none "$root/input"
readonly_dir() {
  mkdir -p "$root$1"
  mount --bind "$1" "$root$1"
  mount -o remount,bind,ro,nosuid,nodev,relatime none "$root$1"
}
readonly_dir /usr/lib/python3.12
readonly_dir /lib/x86_64-linux-gnu
cp -L /lib64/ld-linux-x86-64.so.2 "$root/lib64/"
cp /usr/bin/{setpriv,python3.12} "$root/usr/bin/"
for device in null urandom random; do
  touch "$root/dev/$device"
  mount --bind "/dev/$device" "$root/dev/$device"
done
mount -t proc -o nodev,nosuid,noexec proc "$root/proc"
mount -o remount,bind,ro,nosuid,nodev,noexec,relatime none "$root/proc"
ip link set lo up
hostname flowpilot-fixture
# GUEST_CODE
# CAPTURE_CODE
cd /
ulimit -c 0
ulimit -f 4096
exec /usr/sbin/chroot "$root" /usr/bin/setpriv --bounding-set=-all --no-new-privs \
  --inh-caps=-all --ambient-caps=-all /usr/bin/python3.12 -IB /fixture.py "$1" "$2" </dev/null
