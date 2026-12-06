#!/usr/bin/env bash
# Prepare a fresh Ubuntu VPS for WESKA INK and install Coolify. Idempotent.
# Usage (on the server): sudo bash bootstrap-server.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Lance ce script avec sudo." >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
SSH_USER="${SUDO_USER:-root}"
SSH_HOME="$(getent passwd "$SSH_USER" | cut -d: -f6)"

echo "==> Mises à jour système"
apt-get update -q
apt-get -y -q upgrade
apt-get -y -q install ufw fail2ban unattended-upgrades curl ca-certificates

echo "==> Mises à jour de sécurité automatiques"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
CONF

echo "==> Fichier d'échange (2 Go) pour les constructions d'images"
if ! swapon --show | grep -q .; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "==> SSH : connexion par clé uniquement"
if [[ -s "$SSH_HOME/.ssh/authorized_keys" || -s /root/.ssh/authorized_keys ]]; then
  # "00-": sshd keeps the FIRST value it reads, and the image's 50-cloud-init.conf turns
  # passwords back on.
  cat > /etc/ssh/sshd_config.d/00-weska.conf <<'CONF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
CONF
  rm -f /etc/ssh/sshd_config.d/10-weska.conf
  sshd -t && systemctl reload ssh
else
  echo "   Aucune clé SSH trouvée : mot de passe laissé actif pour ne pas te bloquer."
fi

echo "==> fail2ban (blocage des attaques SSH)"
systemctl enable --now fail2ban

echo "==> Pare-feu : 22, 80, 443 et 8000 (interface Coolify, à fermer une fois son domaine en place)"
ufw default deny incoming
ufw default allow outgoing
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 8000/tcp
ufw --force enable

echo "==> Installation de Coolify"
if [[ ! -d /data/coolify ]]; then
  curl -fsSL https://cdn.coollabs.io/coolify/install.sh | bash
else
  echo "   Coolify déjà installé."
fi

IP="$(curl -4 -fsS https://ifconfig.me || hostname -I | awk '{print $1}')"
echo
echo "Terminé. Ouvre http://$IP:8000 pour créer le compte administrateur de Coolify."
