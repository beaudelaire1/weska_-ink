# WESKA INK

Boutique Django/HTMX en français, avec catalogue public, panier, tunnel de commande, paiement Stripe Checkout, stock partagé boutique/caisse, interface POS et espace de gestion métier.

## Démarrage local

Python 3.12 ou plus récent est recommandé. Django 5.2 est utilisé.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py setup_roles
python manage.py createsuperuser
python manage.py runserver
```

Ouvre ensuite `http://127.0.0.1:8000/`. La boutique publique est sur `/`, l'espace client sur `/mon-compte/`, l'espace de gestion métier sur `/gestion/` (connexion dédiée sur `/gestion/connexion/`), la facturation sur `/gestion/factures/`, la caisse sur `/equipe/caisse/`, les commandes sur `/gestion/commandes/`, les stocks sur `/equipe/stock/` et l'administration Django technique sur `/gestion-technique/`.

Le catalogue réel est à renseigner par WESKA INK dans l'espace de gestion, avec ses produits, prix, stocks et photos. `python manage.py seed_demo` reste disponible uniquement pour remplir un environnement de démonstration avec des exemples fictifs.

## Configuration à renseigner avant la vente

- **Produits, collections et prix** : espace de gestion métier. Les prix sont saisis en euros avec deux décimales. Une ligne de stock est créée automatiquement pour chaque nouveau produit; le stock de départ est ajouté à l'historique.
- **Zones et tarifs de livraison** : espace de gestion → Livraisons. Tant qu'aucune zone active n'existe, seul le retrait est proposé.
- **Stripe** : renseigne `STRIPE_SECRET_KEY` et `STRIPE_WEBHOOK_SECRET` dans `.env`; configure le webhook Stripe vers `/paiements/stripe/webhook/` pour `checkout.session.completed` et `checkout.session.expired`. Le montant est recalculé côté serveur, puis vérifié sur le webhook signé.
- **Paiements POS** : `WESKA_POS_PAYMENT_METHODS=CASH,CARD` dans `.env`; adapte la liste aux moyens effectivement retenus.
- **Retrait, e-mail, mentions légales, CGV et confidentialité** : complète les informations d'exploitation avant l'ouverture publique. Les pages juridiques affichent encore des textes provisoires. Le formulaire `/contact/` transmet les messages aux adresses de `WESKA_ADMIN_EMAILS`, ou à `DEFAULT_FROM_EMAIL` si la liste est vide.
- **Espace client** : configure l'envoi SMTP pour les e-mails de confirmation. Un compte n'est activé qu'après vérification de l'adresse; les commandes passées avec cette adresse vérifiée apparaissent dans son historique.
- **Notifications** : les notifications en application sont disponibles dans `/gestion/notifications/` pour l'équipe et `/mon-compte/notifications/` pour les clients connectés. Elles couvrent les nouvelles commandes web et caisse, paiements, changements de statut, annulations, suivi, factures, avoirs et seuils de stock bas. Les e-mails transactionnels de commande, vérification et réinitialisation partagent le gabarit HTML WESKA INK avec une version texte de secours. Les clients reçoivent des e-mails aux étapes de commande et pour leurs documents; l'équipe en reçoit pour les nouvelles commandes, paiements, annulations et alertes de stock. Pour Gmail, garde `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, `EMAIL_HOST=smtp.gmail.com`, le port `587` et TLS activé. Mets l'adresse Gmail dans `EMAIL_HOST_USER`, `DEFAULT_FROM_EMAIL` et, pour recevoir les alertes équipe à cette adresse, `WESKA_ADMIN_EMAILS`. Google exige une validation SMTP et généralement un mot de passe d'application créé après activation de la validation en deux étapes; saisis-le dans `EMAIL_HOST_PASSWORD`, sans le commiter. Renseigne aussi `WESKA_SITE_URL`. Les échecs d'e-mail sont conservés et peuvent être relancés depuis la boîte équipe ou par commande.
- **Facturation** : dans `/gestion/factures/`, renseigne les paramètres juridiques et fiscaux avant toute émission. Les taux de TVA et les mentions doivent être validés pour l'entreprise et les produits; l'application bloque l'émission si des champs obligatoires manquent. Les factures émises sont numérotées, figées et téléchargeables en PDF; les corrections se font par avoir. Les commandes remisées restent en brouillon, car la ventilation fiscale des remises n'est pas configurée.
- **Images** : téléverse les visuels produit et de collection dans l'espace de gestion. Les visuels SVG inclus sont des illustrations de remplacement. Pour un stockage S3 compatible, configure `AWS_STORAGE_BUCKET_NAME`, `AWS_S3_REGION_NAME` et éventuellement `AWS_S3_ENDPOINT_URL` / `AWS_S3_CUSTOM_DOMAIN`; les médias restent locaux si aucun bucket n'est indiqué.

Les groupes `Administrateurs`, `Gestionnaires` et `Opérateurs de vente` sont préparés par `setup_roles`. Crée les comptes d'équipe avec Django Admin, coche « équipe », puis assigne le groupe adapté. Un superutilisateur conserve tous les droits. L'accès métier est visible comme « Espace équipe » dans la boutique et comme « Administration » pour les comptes d'équipe. La fiche de commande réunit les articles, l'adresse ou le retrait, l'historique de statut, les notes internes et les informations de suivi; les coordonnées et achats d'un client se trouvent dans sa fiche.

Les connexions administratives sont protégées par django-axes : cinq tentatives erronées pour une même combinaison nom d'utilisateur/adresse IP déclenchent un verrouillage temporaire d'une heure.

## PostgreSQL et déploiement Docker

En local, l'application utilise SQLite. `DATABASE_URL` active PostgreSQL quand cette variable est définie.

```powershell
Copy-Item .env.example .env
# Dans .env, remplacer les valeurs d'exemple : clé secrète, DJANGO_DEBUG=False, hôtes, Stripe et e-mail.
$env:POSTGRES_PASSWORD = "un-mot-de-passe-long"
docker compose up --build
```

En production, l'application refuse de démarrer si `DJANGO_SECRET_KEY` est absente ou conserve la valeur d'exemple. Définis `DJANGO_ALLOWED_HOSTS` avec le nom de domaine réellement utilisé.

Le conteneur applique les migrations, prépare les rôles, collecte les fichiers statiques puis démarre Gunicorn. Le média local Docker est persistant via un volume; un backend S3 compatible peut être activé par variables d'environnement. Configure aussi des sauvegardes PostgreSQL hors de cet hôte. N'utilise pas le mot de passe de démonstration du fichier Compose en production.

## Opérations utiles

```powershell
python manage.py makemigrations
python manage.py migrate
python manage.py setup_roles
python manage.py test
python manage.py expire_reservations
python manage.py retry_notification_emails
python manage.py send_notification_preview --to adresse-de-test@example.com
python manage.py collectstatic --noinput
```

Planifie `expire_reservations` et `retry_notification_emails` régulièrement (par exemple toutes les 5 minutes) avec le planificateur de tâches de l'hébergeur. La première commande annule les commandes web impayées expirées et restitue leurs quantités réservées; la seconde reprend les e-mails en attente ou en échec, jusqu'à cinq tentatives par notification. `send_notification_preview` envoie un aperçu client avec l'image du produit ou, à défaut, la même illustration que celle affichée sur le site; cette illustration est intégrée au message pour qu'elle reste visible sans accès public au serveur. Ajoute `--product-id ID` pour choisir un produit précis. Configure les journaux, les sauvegardes et la supervision Stripe selon l'environnement choisi.

## Périmètre inclus

- Vitrine responsive avec filtres HTMX, collections, fiches produit et pages d'information provisoires.
- Panier de session, coordonnées de commande, retrait/livraison par zones, réservation temporaire de stock.
- Stripe Checkout côté serveur et webhook signé, avec traitement idempotent des événements.
- Point de vente, encaissement physique configuré, décrément de stock atomique et historique partagé.
- Espace de gestion métier avec indicateurs de vente et facturation, suivi des commandes, clients, gestion des produits et collections, alertes et historique des mouvements de stock.
- Espace client avec activation par e-mail, historique et détail des commandes, suivi de préparation et téléchargement des factures émises.
- Facturation depuis les commandes payées, séquence distincte pour factures et avoirs, copie figée des données vendeur/client, ventilation TVA configurable, PDF de facture et d'avoir, et plafonnement des avoirs au montant restant.
- Notifications en application pour l'équipe et les clients, avec e-mails selon l'événement et reprise contrôlée des envois en échec.

La fidélité, les promotions, les prestations de pose, le remboursement Stripe, les exports comptables et la transmission de factures électroniques ne sont pas inclus. Les textes juridiques et règles commerciales du document source doivent être validés et renseignés par WESKA INK avant mise en production.
# weska_-ink
