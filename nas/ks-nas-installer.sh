#!/bin/bash
# Installer Kontrollsenter-verktøyene på NAS-en og slå på funksjonene.
set -u
install -m 755 /tmp/ks-nas /usr/local/sbin/ks-nas
install -m 755 /tmp/ks-del-server /usr/local/sbin/ks-del-server
printf '#!/bin/sh\n# Transmission: ferdig torrent -> sorter i Filmer/Serier\nexec /usr/local/sbin/ks-nas torrent-ferdig >/dev/null 2>&1\n' > /usr/local/sbin/ks-nas-torrent-ferdig
chmod 755 /usr/local/sbin/ks-nas-torrent-ferdig
mkdir -p /etc/kontrollsenter /var/lib/kontrollsenter
chgrp debian-transmission /var/lib/kontrollsenter 2>/dev/null; chmod 2775 /var/lib/kontrollsenter
[ -f /etc/kontrollsenter/nas.json ] || echo '{}' > /etc/kontrollsenter/nas.json
chmod 644 /etc/kontrollsenter/nas.json
export DEBIAN_FRONTEND=noninteractive
apt-get -q update >/dev/null 2>&1
/usr/local/sbin/ks-nas apply
echo "== natt (plassoversikt) startes i bakgrunnen"; systemctl start --no-block ks-nas-natt.service
systemctl is-active smbd minidlna transmission-daemon smartmontools ks-del ks-nas-tick.timer ks-nas-natt.timer | paste -sd' '
echo FERDIG
