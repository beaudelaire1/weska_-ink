# Déployer WESKA INK sur un serveur OVH avec Coolify

Ce guide met la boutique en production avec `docker-compose.coolify.yml`.
Coolify gère le HTTPS (certificats Let's Encrypt via Traefik), le site, les photos produits
et les sauvegardes chiffrées tournent dans des conteneurs séparés.

| Service   | Rôle |
|-----------|------|
| `db`      | PostgreSQL 17, volume `postgres-data` |
| `migrate` | applique les migrations à chaque déploiement, puis s'arrête |
| `web`     | Django + Gunicorn (port 8000), domaine principal |
| `worker`  | tâches planifiées : réservations expirées, e-mails, purge RGPD, surveillance des sauvegardes |
| `media`   | Caddy en lecture seule, sert les photos sur un sous-domaine (port 8080) |
| `backup`  | sauvegarde quotidienne chiffrée vers OVH Object Storage |

## 1. Préparer le serveur et les DNS

1. Un VPS OVH (2 vCPU / 4 Go suffisent), Ubuntu 24.04, Coolify installé
   (`curl -fsSL https://cdn.coollabs.io/coolify/install.sh | bash`).
2. Deux enregistrements DNS de type A vers l'IP du serveur, par exemple
   `boutique.weskaink.fr` (site) et `media.weskaink.fr` (photos).
3. Pare-feu : seuls les ports 22, 80 et 443 ouverts (8000 de Coolify à fermer une fois le
   domaine de Coolify lui-même configuré).

## 2. Préparer les sauvegardes (à faire une seule fois)

1. **Clé de chiffrement** sur ton ordinateur, pas sur le serveur :
   `age-keygen -o weska-backup.key`. La ligne `# public key: age1...` est la clé publique.
   Range le fichier `weska-backup.key` (clé privée) dans ton gestionnaire de mots de passe et
   sur une clé USB. **Sans elle, aucune sauvegarde n'est restaurable.**
2. **OVH Object Storage** (Public Cloud > Object Storage) : crée un conteneur S3, par exemple
   `weska-ink-backups`, région GRA, puis un utilisateur S3 avec droits lecture/écriture.
   Note l'access key, la secret key et le point d'accès (`https://s3.gra.io.cloud.ovh.net`).
   Active si possible le verrouillage d'objets (object lock) sur le conteneur.

## 3. Créer la ressource dans Coolify

1. *New Resource* > dépôt GitHub `beaudelaire1/weska_-ink` (via la GitHub App Coolify), branche `main`.
2. *Build Pack* : **Docker Compose**, fichier `/docker-compose.coolify.yml`.
3. Domaines : service `web` → `https://boutique.weskaink.fr`, service `media` →
   `https://media.weskaink.fr`. Coolify remplit `SERVICE_URL_WEB` / `SERVICE_URL_MEDIA`
   et génère les certificats.
4. Variables d'environnement à renseigner (les autres sont générées par Coolify) :

| Variable | Valeur |
|----------|--------|
| `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY` | clés **live** Stripe |
| `STRIPE_WEBHOOK_SECRET` | secret du webhook (étape 4) |
| `EMAIL_HOST_PASSWORD` | mot de passe de la boîte Hostinger `contact@weska-ink.fr` (voir section E-mail) |
| `BACKUP_AGE_RECIPIENT` | clé publique `age1...` |
| `BACKUP_S3_BUCKET`, `BACKUP_S3_ENDPOINT`, `BACKUP_S3_REGION` | `weska-ink-backups`, `https://s3.gra.io.cloud.ovh.net`, `gra` |
| `BACKUP_S3_ACCESS_KEY`, `BACKUP_S3_SECRET_KEY` | identifiants de l'utilisateur S3 |
| `SENTRY_DSN` (facultatif) | suivi des erreurs |
| `WESKA_TRUSTED_PROXY_COUNT` | `1` par défaut, `2` si Cloudflare est placé devant |

Facultatives : `BACKUP_HOUR` (3 h, heure de Cayenne), `BACKUP_RETENTION_DAYS` (30),
`BACKUP_PREFIX` (`weska-ink`).

5. *Deploy*. Une fois `web` en bonne santé, crée le compte administrateur depuis le terminal
   Coolify du service `web` : `python manage.py createsuperuser`.

## 4. Brancher Stripe

Dans Stripe > Développeurs > Webhooks, ajoute l'URL
`https://boutique.weskaink.fr/paiements/stripe/webhook/` avec les événements
`checkout.session.completed` et `checkout.session.expired`, puis copie le secret `whsec_...`
dans `STRIPE_WEBHOOK_SECRET` et redéploie.

## 5. Surveillance

- `https://boutique.weskaink.fr/sante/` répond `ok`/`degraded`. Avec l'en-tête
  `X-Health-Token: <WESKA_HEALTH_TOKEN>` (valeur visible dans Coolify) et `?strict=1`, la page
  renvoie 503 si une tâche ou la sauvegarde échoue ou a pris du retard.
- Branche un moniteur externe gratuit (UptimeRobot, Better Stack) sur cette URL.
- En cas d'échec, l'équipe reçoit aussi une alerte dans le back-office et par e-mail.

## 6. Sauvegardes et restauration

Chaque nuit, `backup` exporte la base (`pg_dump`), **vérifie l'export en le restaurant dans
une base de contrôle**, chiffre la base et les photos avec la clé publique, puis les envoie dans
`daily/`. Le 1er du mois, une copie va dans `monthly/` et n'est jamais purgée (factures :
conservation 10 ans). Les copies quotidiennes de plus de 30 jours sont supprimées.

Lancer une sauvegarde à la main : terminal du service `backup`, `backup.sh run`.

Restaurer (terminal du service `backup`) :

```sh
# 1. Déposer temporairement la clé privée dans le conteneur
cat > /tmp/key.txt          # coller le contenu de weska-backup.key, puis Ctrl-D
export BACKUP_AGE_IDENTITY_FILE=/tmp/key.txt
restore.sh list
# 2. Restaurer dans une base à part pour vérifier
restore.sh db latest weska_restore
# 3. Restaurer les photos (le volume média doit être monté en écriture)
restore.sh media latest
rm /tmp/key.txt
```

Pour basculer définitivement sur la base restaurée, arrête `web` et `worker`, restaure dans la
base principale (`restore.sh db <horodatage>`), puis redémarre.

**Teste une restauration chaque trimestre** (dans `weska_restore`) et note la date : une
sauvegarde jamais restaurée n'est pas une sauvegarde.

## E-mail (Hostinger)

Le site envoie depuis la boîte Hostinger `contact@weska-ink.fr`, par `smtp.hostinger.com`
en SSL sur le port 465. Ces valeurs sont déjà les valeurs par défaut ; seul
`EMAIL_HOST_PASSWORD` est à saisir. Pour changer d'expéditeur ou de destinataires des
alertes, renseigne `DEFAULT_FROM_EMAIL`, `EMAIL_HOST_USER` et `WESKA_ADMIN_EMAILS`.

Enregistrements DNS du domaine `weska-ink.fr` (hPanel > E-mails > Configuration DNS les
indique et vérifie) :

| Type | Nom | Valeur |
|------|-----|--------|
| MX | `@` | `mx1.hostinger.com` (priorité 5) et `mx2.hostinger.com` (priorité 10) |
| TXT (SPF) | `@` | `v=spf1 include:_spf.mail.hostinger.com ~all` — un seul enregistrement SPF |
| CNAME (DKIM) | `hostingermail-a._domainkey`, `-b`, `-c` | valeurs données par hPanel |
| TXT (DMARC) | `_dmarc` | `v=DMARC1; p=none; rua=mailto:contact@weska-ink.fr` puis `p=quarantine` après 2 à 4 semaines sans échec |

Test d'envoi depuis le terminal du service `web` :
`python manage.py sendtestemail ton-adresse@exemple.fr`.
Vérifie ensuite sur <https://www.mail-tester.com> que SPF, DKIM et DMARC passent.

## 7. Après la mise en ligne

- Révoque l'ancien mot de passe d'application Gmail présent dans l'historique du dépôt.
- Vérifie qu'une commande test (mode Stripe test) passe en « payée » puis se rembourse.
- Vérifie le lendemain matin que `/sante/` indique une sauvegarde réussie.
