# Normes appliquées au site public

Ce document résume les règles suivies par la vitrine et comment les vérifier. À relire avant toute
modification de l'en-tête, du pied de page, des formulaires ou des fiches produit.

## Architecture de l'information
- Navigation principale courte : **Boutique** (sous-menu : tous les motifs + collections), Notre histoire, FAQ, Contact.
  Les collections ne sont pas au même niveau que les pages : ce sont des filtres de la boutique.
- Compte, recherche et panier sont des actions, à droite de l'en-tête, avec une icône et un nom accessible.
- Pied de page en colonnes : Boutique, Aide, Compte. Fil d'Ariane sur les collections et les fiches produit.

## Accessibilité (WCAG 2.2 niveau AA)
- Sous-menu selon le motif « disclosure » WAI-ARIA : bouton avec `aria-expanded` et `aria-controls`,
  fermeture par Échap avec retour du focus, ouverture au survol uniquement sur les appareils à pointeur.
- Page courante signalée par `aria-current`. Lien d'évitement « Aller au contenu ».
- Contraste du texte d'au moins 4,5:1 (`--muted: #625e56`). Le cuivre n'est jamais utilisé pour du texte courant.
- Le focus ne passe pas sous l'en-tête collant (`scroll-padding-top`, critère 2.4.11).
- Cibles tactiles d'au moins 44 px dans l'en-tête et sur les cartes produit (critère 2.5.8 : 24 px minimum).
- Nom accessible qui contient le texte visible (critère 2.5.3) : logo, bouton panier.
- Formulaires : un seul gabarit (`templates/forms/field.html`) avec libellé, aide, erreurs et `aria-invalid`.
- Animations désactivées avec `prefers-reduced-motion`.

## SEO technique
- `<link rel="canonical">` sur chaque page, sans paramètres de filtre ou de tri.
- `noindex` sur le compte client, le panier, la commande et le paiement (en plus de robots.txt).
- Open Graph (type `product` sur les fiches, prix et devise), données structurées schema.org :
  `OnlineStore` et `WebSite` (avec recherche) sur l'accueil, `Product` + `Offer` et `BreadcrumbList` sur les fiches,
  `BreadcrumbList` sur les collections. Aucune note ni avis inventé (`core/seo.py`).
- Sitemap : pages fixes, collections, produits.
- Icônes : favicon SVG et ICO (16, 32, 48 px, aussi servie à `/favicon.ico`), `apple-touch-icon` 180 px,
  manifeste `/site.webmanifest` avec icônes 192 et 512 px et une icône « maskable » pour Android.
  Générées par `python scripts/generate_icons.py` (après `npm ci`) à partir du monogramme provisoire
  Cormorant Garamond ; à régénérer depuis le logo maître dès sa livraison.

## Performance
- Polices et scripts servis depuis le site (`static/vendor`), police principale préchargée, `font-display: swap`.
- Fichiers statiques hachés et compressés par WhiteNoise : pas de paramètre `?v=` à maintenir.
- Images produit en `loading="lazy"`, sauf la première de l'accueil (`fetchpriority="high"`).

## Animations
- `static/css/motion.css` et `static/js/motion.js` : ouverture de l'accueil, apparition en cascade au
  défilement (IntersectionObserver), cartes produits (dévoilement, inclinaison et reflet au survol de la
  souris, coche après ajout), ombre de l'en-tête.
- Seules `opacity`, `translate`, `scale`, `transform` et `clip-path` sont animées : aucun décalage de mise
  en page (CLS 0).
- « Réduire les animations » du système est respecté : `base.html` ne pose `html.motion` que si le
  mouvement est permis, et rien n'est masqué sans cette classe. Sans JavaScript, tout reste visible.
- Contrôle automatique : `core/tests_e2e.py` (apparition au défilement, rien de masqué en mouvement réduit).

## Vérification
Audit du 3 décembre 2026 sur 14 pages, en 1440 px et 390 px de large :
- axe-core 4.14.1 (règles WCAG 2.0, 2.1, 2.2 A/AA et bonnes pratiques) : aucune violation ;
- Lighthouse 13.6 : Performance 100, Accessibilité 100, SEO 100.

Après les animations (4 décembre 2026) : axe-core sans violation sur les 14 pages après défilement
complet ; Lighthouse sur l'accueil et la boutique : Performance 99, Accessibilité 100, SEO 100, CLS 0.
