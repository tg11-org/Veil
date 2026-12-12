# Docker mounts its own file over /etc/resolv.conf, or over the target of that
# link. An installed system has only the link when it starts.
for file in /etc/resolv.conf /run/systemd/resolve/stub-resolv.conf; do
  umount "$file" 2>/dev/null
done
rm -rf /run/systemd/resolve
ln -sf ../run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
exec /sbin/init
