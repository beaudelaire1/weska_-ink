# WESKA INK

Boutique Django/HTMX en français, avec catalogue public, panier, tunnel de commande, paiement Stripe Checkout, stock partagé boutique/caisse, interface POS et espace de gestion métier.

## Démarrage local

Python **3.13** est la seule version de référence (fichier `.python-version`, image Docker et CI). Django 5.2 LTS est utilisé. Sous Windows, installe Python 3.13 puis recrée l'environnement virtuel avec `py -3.13`.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.txt
python -m pip install --require-hashes -r requirements-dev.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py setup_roles
python manage.py createsuperuser
python manage.py runserver
```

Ouvre ensuite `http://127.0.0.1:8000/`. La boutique publique est sur `/`, l'espace client sur `/mon-compte/`, l'espace de gestion métier sur `/gestion/` (connexion dédiée sur `/gestion/connexion/`), la facturation sur `/gestion/factures/`, la caisse sur `/equipe/caisse/`, les commandes sur `/gestion/commandes/`, les stocks sur `/equipe/stock/` et l'administration Django technique sur `/gestion-technique/`.

Le catalogue réel est à renseigner par WESKA INK dans l'espace de gestion, avec ses produits, prix, stocks et photos. `python manage.py seed_demo` remplit un environnement de test ou de démonstration avec 12 produits fictifs complets (visuels, fiches, stocks, tous les statuts) ; relancé, il met à jour les mêmes références sans doublon (`--images` remplace aussi les visuels).

## Configuration à renseigner avant la vente

- **Produits, collections et prix** : espace de gestion métier. Les prix sont saisis en euros avec deux décimales. Une ligne de stock est créée automatiquement pour chaque nouveau produit; le stock de départ est ajouté à l'historique.
- **Zones et tarifs de livraison** : espace de gestion → Livraisons. Tant qu'aucune zone active n'existe, seul le retrait est proposé.
- **Stripe** : renseigne `STRIPE_SECRET_KEY` et `STRIPE_WEBHOOK_SECRET` dans `.env`; configure le webhook Stripe vers `/paiements/stripe/webhook/` pour `checkout.session.completed` et `checkout.session.expired`. Le montant est recalculé côté serveur, puis vérifié sur le webhook signé.
- **Paiements POS** : `WESKA_POS_PAYMENT_METHODS=CASH,CARD` dans `.env`; adapte la liste aux moyens effectivement retenus.
- **Retrait, e-mail, mentions légales, CGV et confidentialité** : complète les informations d'exploitation avant l'ouverture publique. Les pages juridiques affichent encore des textes provisoires. Le formulaire `/contact/` transmet les messages aux adresses de `WESKA_ADMIN_EMAILS`, ou à `DEFAULT_FROM_EMAIL` si la liste est vide.
- **Espace client** : configure l'envoi SMTP pour les e-mails de confirmation. Un compte n'est activé qu'après vérification de l'adresse; les commandes passées avec cette adresse vérifiée apparaissent dans son historique.
- **Notifications** : les notifications en application sont disponibles dans `/gestion/notifications/` pour l'équipe et `/mon-compte/notifications/` pour les clients connectés. Elles couvrent les nouvelles commandes web et caisse, paiements, changements de statut, annulations, suivi, factures, avoirs et seuils de stock bas. Les e-mails transactionnels de commande, vérification et réinitialisation partagent le gabarit HTML WESKA INK avec une version texte de secours. Les clients reçoivent des e-mails aux étapes de commande et pour leurs documents; l'équipe en reçoit pour les nouvelles commandes, paiements, annulations et alertes de stock. Les e-mails partent de la boîte Hostinger `contact@weska-ink.fr` (`smtp.hostinger.com`, port 465 en SSL), valeurs par défaut du projet : saisis seulement le mot de passe de la boîte dans `EMAIL_HOST_PASSWORD`, sans le commiter. Les alertes équipe vont à `WESKA_ADMIN_EMAILS`. Les DNS (SPF, DKIM, DMARC) sont décrits dans `docs/deploiement-coolify.md`. Renseigne aussi `WESKA_SITE_URL`. Les échecs d'e-mail sont conservés et relancés automatiquement par le worker, ou à la main depuis la boîte équipe.
- **Facturation** : dans `/gestion/factures/`, renseigne les paramètres juridiques et fiscaux avant toute émission. Les taux de TVA et les mentions doivent être validés pour l'entreprise et les produits; l'application bloque l'émission si des champs obligatoires manquent. Les factures émises sont numérotées, figées et téléchargeables en PDF; les corrections se font par avoir. Les commandes remisées restent en brouillon, car la ventilation fiscale des remises n'est pas configurée.
- **Images** : téléverse les visuels produit et de collection dans l'espace de gestion. Les visuels SVG inclus sont des illustrations de remplacement. Pour un stockage S3 compatible, configure `AWS_STORAGE_BUCKET_NAME`, `AWS_S3_REGION_NAME` et éventuellement `AWS_S3_ENDPOINT_URL` / `AWS_S3_CUSTOM_DOMAIN`; les médias restent locaux si aucun bucket n'est indiqué.

Les groupes `Administrateurs`, `Gestionnaires` et `Opérateurs de vente` sont préparés par `setup_roles`. Crée les comptes d'équipe avec Django Admin, coche « équipe », puis assigne le groupe adapté. Un superutilisateur conserve tous les droits. L'accès métier est visible comme « Espace équipe » dans la boutique et comme « Administration » pour les comptes d'équipe. La fiche de commande réunit les articles, l'adresse ou le retrait, l'historique de statut, les notes internes et les informations de suivi; les coordonnées et achats d'un client se trouvent dans sa fiche.

Les connexions administratives sont protégées par django-axes : cinq tentatives erronées pour une même combinaison nom d'utilisateur/adresse IP déclenchent un verrouillage temporaire d'une heure.

## PostgreSQL et déploiement Docker

En local, l'application utilise SQLite. `DATABASE_URL` active PostgreSQL quand cette variable est définie.

```powershell
Copy-Item .env.example .env
# Dans .env : clé secrète, DJANGO_DEBUG=False, hôtes, origines CSRF, Stripe et e-mail.
$env:POSTGRES_PASSWORD = "un-mot-de-passe-long"
docker compose up --build -d
```

La pile Compose contient quatre services :

- `db` : PostgreSQL 17, données dans le volume `postgres_data` ;
- `migrate` : tâche unique qui applique les migrations et prépare les rôles, avant le démarrage des autres services ;
- `web` : Gunicorn derrière le reverse proxy, image sans `.env` ni base locale, utilisateur non root, fichiers statiques collectés au build, contrôle de santé sur `/sante/` ;
- `worker` : planificateur des tâches de fond (`python manage.py run_scheduler`).

Le fichier `.env` n'est jamais copié dans l'image (`.dockerignore`) : il est injecté au démarrage par Compose. En production, l'application refuse de démarrer si `DJANGO_SECRET_KEY` est absente ou garde la valeur d'exemple. Définis `DJANGO_ALLOWED_HOSTS` et `DJANGO_CSRF_TRUSTED_ORIGINS` avec le nom de domaine réel, et `WESKA_TRUSTED_PROXY_COUNT` selon les proxies placés devant (2 avec Cloudflare et Traefik). Les formulaires publics sont protégés par Cloudflare Turnstile dès que `TURNSTILE_SITE_KEY` et `TURNSTILE_SECRET_KEY` sont renseignées (voir `docs/deploiement-coolify.md`).

### Production avec Coolify (serveur netcup)

La production utilise `docker-compose.coolify.yml` : HTTPS géré par Coolify, photos produits servies par un service `media` sur un sous-domaine, et sauvegarde quotidienne chiffrée (base + photos) vers Cloudflare R2 (Union européenne) avec vérification de restauration. Toute la procédure, variables comprises, est dans [docs/deploiement-coolify.md](docs/deploiement-coolify.md).

## Tâches de fond

`python manage.py run_scheduler` exécute en continu :

| Tâche | Fréquence | Rôle |
| --- | --- | --- |
| `expire_reservations` | 5 min | Annule les commandes web impayées dont la réservation a expiré et rend leur stock. |
| `send_notification_emails` | 1 min | Envoie les e-mails en attente (mode `WESKA_EMAIL_DELIVERY=worker`) et relance ceux en échec, 5 essais maximum. |
| `purge_personal_data` | 1 jour | Applique les durées de conservation (voir RGPD). |

Chaque exécution est enregistrée : *Administration technique → Tâches planifiées* affiche le dernier succès, le dernier résultat et les échecs. Trois échecs consécutifs créent une alerte pour l'équipe. Sur une plateforme sans service permanent, programme `python manage.py run_scheduler --once` toutes les minutes avec le planificateur de l'hébergeur. Les commandes `expire_reservations` et `retry_notification_emails` restent disponibles pour un lancement manuel.

## Supervision

- `/sante/` répond `{"status": "ok"}` ou `"degraded"` (tâche en retard, e-mails abandonnés, réservations ou événements Stripe en souffrance). L'équipe connectée, ou un outil envoyant l'en-tête `X-Health-Token` égal à `WESKA_HEALTH_TOKEN`, obtient le détail. `/sante/?strict=1` renvoie 503 si l'état est dégradé : c'est l'adresse à donner à un service de surveillance externe.
- Alertes dans `/gestion/notifications/` : paiement Stripe à rapprocher (montant incohérent, commande inconnue ou annulée), webhook en échec, tâche planifiée en échec, e-mail abandonné.
- `DJANGO_LOG_FORMAT=json` produit une ligne JSON par événement ; `SENTRY_DSN` active le suivi d'erreurs.

## Paiement, annulation et remboursement

- Si la page de paiement Stripe ne s'ouvre pas, ou si le client la quitte, la page de confirmation propose « Payer ma commande » tant que le stock est réservé.
- Une commande payée non encore remise (payée, en préparation, prête) s'annule depuis sa fiche : *Annuler et rembourser*. Le paiement par carte est remboursé via Stripe (une seule fois, même en cas de double clic), une vente caisse se rembourse au comptoir. Les articles reviennent en stock sauf si la case est décochée, et un avoir est émis automatiquement si la facture l'était.

## RGPD

- Le client télécharge ses données (JSON) et supprime son compte depuis *Mon compte → Mes données*. L'équipe peut effacer une fiche depuis la fiche client (permission « Can delete client »).
- Après effacement, les factures émises gardent leurs mentions (conservation légale de 10 ans) et les commandes restent en comptabilité sans coordonnées ni adresse.
- Conservation automatique : fiches invitées sans achat depuis 3 ans anonymisées, notifications supprimées après 2 ans, inscriptions jamais vérifiées supprimées après 30 jours.
- Le site n'utilise que des cookies strictement nécessaires (session, CSRF, panier) : aucun bandeau de consentement n'est requis tant qu'aucun outil de mesure d'audience ou publicitaire n'est ajouté. La politique de confidentialité doit le mentionner.

## Qualité et dépendances

```powershell
ruff check .
python manage.py makemigrations --check --dry-run
coverage run manage.py test
coverage report --include="*/services.py" --fail-under=85
pip-audit -r requirements.txt --require-hashes --disable-pip
```

La CI GitHub Actions exécute ces contrôles sur chaque push et pull request, avec PostgreSQL (dont un test de réservations concurrentes), plus `check --deploy`, la construction de l'image et la vérification de son contenu. Les dépendances sont déclarées dans `requirements.in` et verrouillées avec leurs hachages dans `requirements.txt` :

```powershell
uv pip compile requirements.in --python-version 3.13 --generate-hashes -o requirements.txt
uv pip compile requirements-dev.in --python-version 3.13 --generate-hashes -o requirements-dev.txt
```

Dependabot propose chaque semaine les mises à jour de sécurité.

## Opérations utiles

```powershell
python manage.py migrate
python manage.py setup_roles
python manage.py run_scheduler --once --force
python manage.py send_notification_preview --to adresse-de-test@example.com --email paiement-confirme
python manage.py collectstatic --noinput
```

`send_notification_preview` envoie pour de vrai, via le SMTP configuré, un e-mail de la boutique tel que les clients ou l'équipe le reçoivent, construit avec la commande la plus récente (mêmes gabarits que Réglages > E-mails clients). `--email` choisit l'e-mail (répétable), `--all` les envoie tous, `--cc` ajoute une copie, `--suffix` complète l'objet.

## Périmètre inclus

- Vitrine responsive avec filtres HTMX, collections, fiches produit et pages d'information provisoires.
- Panier de session, coordonnées de commande, retrait/livraison par zones, réservation temporaire de stock.
- Stripe Checkout côté serveur et webhook signé, avec traitement idempotent des événements, relance du paiement et remboursement intégral d'une commande annulée.
- Point de vente, encaissement physique configuré, décrément de stock atomique et historique partagé.
- Espace de gestion métier avec indicateurs de vente et facturation, suivi des commandes, clients, gestion des produits et collections, alertes et historique des mouvements de stock.
- Espace client avec activation par e-mail, historique et détail des commandes, suivi de préparation et téléchargement des factures émises.
- Facturation depuis les commandes payées, séquence distincte pour factures et avoirs, copie figée des données vendeur/client, ventilation TVA configurable, PDF de facture et d'avoir, et plafonnement des avoirs au montant restant.
- Notifications en application pour l'équipe et les clients, avec e-mails selon l'événement et reprise contrôlée des envois en échec.

La fidélité, les promotions, les prestations de pose, le remboursement partiel, les exports comptables et la transmission de factures électroniques ne sont pas inclus. Les textes juridiques et règles commerciales du document source doivent être validés et renseignés par WESKA INK avant mise en production.
