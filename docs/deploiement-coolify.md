# Déployer WESKA INK sur un serveur netcup avec Coolify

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
| `backup`  | sauvegarde quotidienne chiffrée vers Cloudflare R2 (Union européenne) |

## 1. Préparer le serveur et les DNS

1. Un VPS **netcup VPS 1000 G12.5** (4 vCPU, 8 Go, disque NVMe), datacenter **Nuremberg
   (Allemagne)**, dans l'Union européenne : l'hébergement des données des clients est conforme
   au RGPD sans clause supplémentaire. Cloudflare sert le site au plus près des clients. Un
   serveur de 4 Go serait trop juste : Coolify construit l'image Docker sur le serveur, à côté
   de PostgreSQL, du site et du worker. (Choix du 2026-12-04, les VPS OVH étant en rupture.)
   - **Système** : netcup livre Debian par défaut. Réinstalle Ubuntu 24.04 depuis le
     [Server Control Panel](https://www.servercontrolpanel.de) : *Media* > *Images* > *Official
     Images* > Ubuntu 24.04 > *Minimal*, grande partition unique, et coche ta clé SSH si tu l'as
     enregistrée chez netcup. Le mot de passe root s'affiche à la fin de l'installation.
   - **IP** : *Network* dans le Server Control Panel (IPv4 et IPv6).
   - **Première connexion** : `ssh root@IP_DU_SERVEUR`. Après une réinstallation, si SSH
     signale une clé d'hôte changée : `ssh-keygen -R IP_DU_SERVEUR`.
   - **Préparation et Coolify** : `deploy/bootstrap-server.sh` (mises à jour automatiques, SSH
     par clé, fail2ban, pare-feu, échange de 2 Go) :
     `curl -fsSLO https://raw.githubusercontent.com/beaudelaire1/weska_-ink/main/deploy/bootstrap-server.sh && sudo bash bootstrap-server.sh`
   - **E-mails sortants** : netcup bloque par défaut les e-mails sortants des nouveaux
     serveurs. Le site envoie par `smtp.hostinger.com` (port 465) : vérifie l'envoi après la
     mise en ligne (`python manage.py send_notification_preview`). Pour lever le blocage :
     Server Control Panel > *Servers* > le serveur > onglet *Firewall*, retirer la règle
     « netcup Mail block » (effet immédiat ; la page *Firewall Policies* du compte ne la montre
     pas). Test : `for p in 465 587; do timeout 5 bash -c "</dev/tcp/smtp.hostinger.com/$p" && echo "port $p OK" || echo "port $p BLOQUE"; done`.
   Les sauvegardes partent sur Cloudflare R2 dans l'Union européenne (section 2), hors du serveur.
2. Le domaine passe par Cloudflare (section suivante) : `weska-ink.fr` pour le site,
   `media.weska-ink.fr` pour les photos, tous deux vers l'IP du serveur.
3. Pare-feu : seuls les ports 22, 80 et 443 ouverts (8000 de Coolify à fermer une fois le
   domaine de Coolify lui-même configuré). Une fois Cloudflare actif, limite 80 et 443 aux
   [plages IP de Cloudflare](https://www.cloudflare.com/ips/) (pare-feu *Firewall* du Server Control Panel netcup ou `ufw`) :
   personne ne peut alors contourner Cloudflare en visant l'IP du serveur.

## 1 bis. Domaine sur Cloudflare (DNS, HTTPS, anti-robots)

Cloudflare (offre gratuite) sert de DNS et de bouclier devant le serveur. Les e-mails
restent chez Hostinger : leurs enregistrements ne passent jamais par le proxy.

### Ajouter le domaine

1. Cloudflare > *Add a domain* > `weska-ink.fr`, offre **Free**. Cloudflare importe les
   enregistrements existants : compare-les au tableau ci-dessous avant de continuer.
2. Chez le registraire du domaine (là où `weska-ink.fr` a été acheté), remplace les serveurs
   de noms par les deux que Cloudflare affiche. La bascule prend de quelques minutes à 24 h ;
   Cloudflare envoie un e-mail quand le domaine est actif.
3. Supprime tout DNSSEC actif chez le registraire avant la bascule, puis réactive-le depuis
   Cloudflare (*DNS > Settings > DNSSEC*) en recopiant l'enregistrement DS chez le registraire.

### Enregistrements DNS

| Type | Nom | Valeur | Proxy |
|------|-----|--------|-------|
| A | `@` | IP du serveur | orange (proxied) |
| CNAME | `www` | `weska-ink.fr` | orange |
| A | `media` | IP du serveur | orange |
| A | `coolify` (facultatif) | IP du serveur | orange |
| MX | `@` | `mx1.hostinger.com` (priorité 5), `mx2.hostinger.com` (priorité 10) | — |
| TXT | `@` | `v=spf1 include:_spf.mail.hostinger.com ~all` (un seul SPF) | — |
| CNAME | `hostingermail-a._domainkey`, `-b`, `-c` | valeurs données par hPanel | **gris (DNS only)** |
| TXT | `_dmarc` | `v=DMARC1; p=none; rua=mailto:contact@weska-ink.fr` | — |
| CNAME | `autodiscover`, `autoconfig` (facultatif) | valeurs données par hPanel | **gris** |

Les CNAME DKIM doivent rester en gris : en orange, la signature des e-mails ne se vérifie plus.

### HTTPS

1. *SSL/TLS > Overview* : mode **Full (strict)**. Jamais *Flexible* (boucle de redirection
   avec Django, qui force déjà le HTTPS).
2. *SSL/TLS > Edge Certificates* : *Always Use HTTPS* activé, *Minimum TLS Version* 1.2.
   Laisse le HSTS de Cloudflare désactivé : Django envoie déjà l'en-tête.
3. Premier déploiement : laisse `@` et `media` en **gris** le temps que Coolify obtienne ses
   certificats Let's Encrypt, puis passe-les en orange. Les renouvellements fonctionnent
   ensuite derrière Cloudflare.
4. *Rules > Redirect Rules* : modèle *Redirect from WWW to root*, pour envoyer `www` vers
   `https://weska-ink.fr` (redirection 301).
5. Adresse réelle des visiteurs : `WESKA_CLIENT_IP_HEADER=CF-Connecting-IP` (valeur par défaut
   du fichier Compose). Traefik remplace `X-Forwarded-For` par l'adresse de Cloudflare ; seul
   cet en-tête porte celle du visiteur. Il n'est fiable que si le serveur refuse tout ce qui
   ne vient pas de Cloudflare (pare-feu netcup, section « Pare-feu »). Sans Cloudflare devant,
   vide `WESKA_CLIENT_IP_HEADER` et mets `WESKA_TRUSTED_PROXY_COUNT=1`.

### Protection des formulaires (Turnstile)

L'inscription, les deux connexions (client et équipe), le renvoi du lien de confirmation, le
mot de passe oublié, le contact et la validation de commande passent par Cloudflare Turnstile.
La case Cloudflare est affichée au-dessus du bouton d'envoi et se coche seule pour la plupart
des visiteurs (`TURNSTILE_APPEARANCE=always`, par défaut) ; avec `interaction-only`, elle
n'apparaît qu'en cas de doute. Le serveur revérifie chaque jeton auprès de Cloudflare et refuse un
jeton émis pour un autre formulaire ; si Cloudflare ne répond pas, l'envoi est refusé avec un
message clair (rien ne passe sans vérification).

1. Cloudflare > *Turnstile* > *Add widget* : nom `WESKA INK`, domaine `weska-ink.fr`
   (ajoute aussi `localhost` et `127.0.0.1` pour tester en local avec ces mêmes clés), mode **Managed**,
   pré-autorisation (*pre-clearance*) : non.
2. Recopie la **Site Key** dans `TURNSTILE_SITE_KEY` et la **Secret Key** dans
   `TURNSTILE_SECRET_KEY` (Coolify > *Environment Variables*). La clé secrète ne va jamais
   dans le dépôt.
3. En local, laisse les deux clés vides (vérification désactivée), ou mets les clés de test
   de Cloudflare `1x00000000000000000000AA` / `1x0000000000000000000000000000000AA`.
4. `python manage.py check --deploy` signale un oubli des clés (`core.W001`).

### Réglages de sécurité Cloudflare

- *Security > Bots* : laisse **Bot Fight Mode désactivé**. Sur l'offre gratuite il ne peut
  pas exempter une adresse et bloquerait les appels de Stripe sur
  `/paiements/stripe/webhook/`, donc les confirmations de paiement. Turnstile couvre les
  formulaires.
- *Security > WAF > Custom rules*, une règle *Skip* (toutes les protections) pour
  `URI Path equals /paiements/stripe/webhook/`, placée en premier ; la signature Stripe est
  vérifiée par l'application.
- *Security > Settings* : niveau de sécurité *Medium*, *Browser Integrity Check* activé.
- *Rules > Redirect Rules* : une règle *Redirect from WWW to root* (modèle proposé par
  Cloudflare), ou à la main : `Hostname equals www.weska-ink.fr` → URL dynamique
  `concat("https://weska-ink.fr", http.request.uri.path)`, code **301**, *Preserve query
  string* coché. Le site ne répond que sur `weska-ink.fr` (Django refuse les autres noms) ;
  l'enregistrement `www` doit rester orange (proxifié) pour que la redirection s'applique.
- *Caching* : rien à régler. Cloudflare ne met en cache que les fichiers statiques et les
  photos, jamais les pages ni le panier.

## 2. Préparer les sauvegardes (à faire une seule fois)

1. **Clé de chiffrement** sur ton ordinateur, pas sur le serveur :
   `age-keygen -o weska-backup.key`. La ligne `# public key: age1...` est la clé publique.
   Range le fichier `weska-backup.key` (clé privée) dans ton gestionnaire de mots de passe et
   sur une clé USB. **Sans elle, aucune sauvegarde n'est restaurable.**
2. **Cloudflare R2** (tableau de bord Cloudflare > *R2 Object Storage*) :
   1. *Create bucket* : nom `weska-ink-backups`, *Location* : **Specify jurisdiction > European
      Union (EU)**. Les données restent dans l'UE ; ce choix est définitif pour ce bucket.
      Classe de stockage *Standard*. N'active ni l'accès public ni de domaine.
   2. *Manage API tokens* > *Create Account API token* : nom `weska-backup`, permission
      **Object Read & Write**, limitée au bucket `weska-ink-backups`, sans expiration.
      Copie l'*Access Key ID* et la *Secret Access Key* (affichée une seule fois).
   3. Le point d'accès du bucket UE est `https://<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`
      (l'identifiant de compte est affiché sur la page R2). Région : `auto`.

   Les fichiers sont chiffrés par `age` avant l'envoi : Cloudflare ne voit que des données
   illisibles. Le script supprime lui-même les copies quotidiennes de plus de 30 jours ; ne
   crée pas de règle de cycle de vie qui toucherait `monthly/` (factures, conservation 10 ans).

## 3. Créer la ressource dans Coolify

1. *New Resource* > dépôt GitHub `beaudelaire1/weska_-ink` (via la GitHub App Coolify), branche `main`, *Auto deploy* sur « Deploy on push » : chaque commit fusionné dans `main` est mis en ligne.
2. *Build Pack* : **Docker Compose**, fichier `/docker-compose.coolify.yml`.
3. Domaines : service `web` → `https://weska-ink.fr`, service `media` →
   `https://media.weska-ink.fr:8080`. Le `:8080` indique à Coolify le port interne du serveur
   d'images (sans lui, le proxy vise le port 80 de l'image Caddy et répond 502) ; l'adresse
   publique reste `https://media.weska-ink.fr`. Coolify remplit `SERVICE_URL_WEB` /
   `SERVICE_URL_MEDIA` et génère les certificats.
4. Variables d'environnement : remplis une copie de `deploy/coolify.env.example`, puis
   colle-la dans Coolify (*Developer view*). Les valeurs à saisir et leur provenance :

| Variable | Valeur |
|----------|--------|
| `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY` | clés **live** Stripe |
| `STRIPE_WEBHOOK_SECRET` | secret du webhook (étape 4) |
| `EMAIL_HOST_PASSWORD` | mot de passe de la boîte Hostinger `contact@weska-ink.fr` (voir section E-mail) |
| `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY` | clés du widget Turnstile (section 1 bis) |
| `BACKUP_AGE_RECIPIENT` | clé publique `age1...` |
| `BACKUP_S3_BUCKET`, `BACKUP_S3_ENDPOINT`, `BACKUP_S3_REGION` | `weska-ink-backups`, `https://<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`, `auto` |
| `BACKUP_S3_ACCESS_KEY`, `BACKUP_S3_SECRET_KEY` | Access Key ID et Secret Access Key du jeton R2 |
| `SENTRY_DSN` (facultatif) | suivi des erreurs |
| `WESKA_ADMIN_EMAIL`, `WESKA_ADMIN_PASSWORD` | compte administrateur garanti (`WESKA_ADMIN_USERNAME`, `weska` par défaut) |
| `WESKA_CLIENT_IP_HEADER` | `CF-Connecting-IP` par défaut (adresse réelle du visiteur derrière Cloudflare) |
| `WESKA_TRUSTED_PROXY_COUNT` | utilisé seulement si `WESKA_CLIENT_IP_HEADER` est vide : `1` sans Cloudflare |

Facultatives : `BACKUP_HOUR` (3 h, heure de Cayenne), `BACKUP_RETENTION_DAYS` (30),
`BACKUP_PREFIX` (`weska-ink`).

5. *Deploy*. Le service `migrate` applique les migrations, crée les rôles puis lance
   `ensure_admin` : le compte `WESKA_ADMIN_USERNAME` (par défaut `weska`) est créé ou rétabli
   à chaque déploiement, actif et administrateur, avec le mot de passe `WESKA_ADMIN_PASSWORD`.
   Ce mot de passe fait foi : pour le changer, modifie la variable puis redéploie (un changement
   fait seulement dans la boutique serait annulé au déploiement suivant).

### Reprendre les données d'une installation locale

`export_shop_data` met dans une archive le catalogue, les visuels, les stocks, les zones de
livraison, les codes promo, les contenus, les réglages de facturation et les comptes de l'équipe.
Rien sur les clients : ni comptes clients, ni commandes, paiements, factures ou sessions.

```sh
# Sur l'ordinateur, dans le dossier du projet
python manage.py export_shop_data weska-donnees.tar.gz
scp weska-donnees.tar.gz root@<IP>:/root/

# Sur le serveur, en SSH (pas dans le terminal Coolify, qui s'ouvre dans le conteneur)
ls -l /root/weska-donnees.tar.gz
WEB=$(docker ps --format '{{.Names}}' | grep '^web-' | head -n 1); echo "$WEB"
docker exec -i "$WEB" sh -c 'cat > /tmp/weska-donnees.tar.gz' < /root/weska-donnees.tar.gz
docker exec "$WEB" python manage.py import_shop_data /tmp/weska-donnees.tar.gz
rm /root/weska-donnees.tar.gz
```

L'import refuse une boutique qui contient déjà des produits, et tout est annulé si une ligne
échoue. Les comptes de l'équipe gardent leur mot de passe local, sauf le compte garanti.

## 4. Brancher Stripe

Dans Stripe > Développeurs > Webhooks, ajoute l'URL
`https://weska-ink.fr/paiements/stripe/webhook/` avec les événements
`checkout.session.completed` et `checkout.session.expired`, puis copie le secret `whsec_...`
dans `STRIPE_WEBHOOK_SECRET` et redéploie.

## 5. Surveillance

- `https://weska-ink.fr/sante/` répond `ok`/`degraded`. Avec l'en-tête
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

## Déconnexion automatique de l'équipe

Les comptes de l'équipe (gestion, caisse, stock, administration technique) sont déconnectés
après **15 minutes sans activité**. L'échéance est tenue par le serveur et repart à chaque
page ou action ; une minute avant, une fenêtre propose « Rester connecté ». Les comptes
clients ne sont pas concernés (leur panier et leur paiement ne sont jamais interrompus).
Pour changer la durée : `WESKA_STAFF_IDLE_TIMEOUT_SECONDS` (en secondes, `0` désactive).

## E-mail (Hostinger)

Le site envoie depuis la boîte Hostinger `contact@weska-ink.fr`, par `smtp.hostinger.com`
en SSL sur le port 465. Ces valeurs sont déjà les valeurs par défaut ; seul
`EMAIL_HOST_PASSWORD` est à saisir. Pour changer d'expéditeur ou de destinataires des
alertes, renseigne `DEFAULT_FROM_EMAIL`, `EMAIL_HOST_USER` et `WESKA_ADMIN_EMAILS`.

Les alertes de l'équipe (commande, stock, message de contact…) partent **uniquement** vers
`WESKA_ADMIN_EMAILS`. Les adresses personnelles des comptes de gestion, y compris celle de
`WESKA_ADMIN_EMAIL`, ne reçoivent aucune alerte : ces comptes voient les notifications dans
Gestion > Notifications. Si `WESKA_ADMIN_EMAILS` est vide, les comptes reprennent les alertes
par e-mail, pour qu'aucune ne se perde. Les clients ne reçoivent que les e-mails qui les
concernent (leur commande, leur compte).

Les enregistrements DNS (MX, SPF, DKIM, DMARC) sont dans le tableau de la section 1 bis :
la zone est gérée chez Cloudflare, pas chez Hostinger. hPanel > E-mails > *Configuration DNS*
indique les valeurs DKIM exactes et confirme quand tout est en place.

Test d'envoi depuis le terminal du service `web` :
`python manage.py sendtestemail ton-adresse@exemple.fr`.
Vérifie ensuite sur <https://www.mail-tester.com> que SPF, DKIM et DMARC passent.

### Si les e-mails ne partent pas

Les pages ne parlent jamais au serveur SMTP : elles mettent l'e-mail en file, et c'est le
service `worker` qui l'envoie dans la minute. Dans l'ordre :

1. **Le service `worker` tourne-t-il ?** Dans Coolify, il doit être *Running*. S'il est
   arrêté, les e-mails s'accumulent sans erreur visible.
2. **Le SMTP répond-il ?** Terminal du service `worker` :
   `python manage.py sendtestemail ton-adresse@exemple.fr`. L'erreur affichée est celle de
   Hostinger : `535 Authentication failed` = mauvais `EMAIL_HOST_PASSWORD` ;
   délai dépassé = port 465 encore bloqué chez netcup (règle « netcup Mail block »).
3. **Que dit la file ?** `/gestion-technique/core/outgoingemail/` liste les e-mails de compte
   non envoyés avec la dernière erreur du serveur, et Gestion > Notifications celles de
   l'équipe. `/sante/` passe en `degraded` (`backlog.emails_not_sent`) dès qu'un e-mail
   attend depuis plus de 15 minutes.

Après avoir corrigé une variable dans Coolify, redéploie : les e-mails en file repartent
seuls.

## 7. Après la mise en ligne

- Révoque l'ancien mot de passe d'application Gmail présent dans l'historique du dépôt.
- Vérifie qu'une commande test (mode Stripe test) passe en « payée » puis se rembourse.
- Vérifie le lendemain matin que `/sante/` indique une sauvegarde réussie.
