# Charte graphique v1.0 et site : contrôle point par point

Référence : `Charte_graphique_WESKA_INK_v1.docx`. Contrôle du 3 décembre 2026.
Les couleurs ne sont écrites qu'à un seul endroit, `static/css/tokens.css`. Toutes les autres feuilles de style (site, espace client, backoffice) utilisent ces variables.

| § | Règle de la charte | Avant cette correction | Maintenant |
|---|---|---|---|
| 03 | Six couleurs : noir chaud #171312, crème #F6F0E8, nude #D9C2AE, brun #765344, cuivre #B77B61, rose poudré #C98F91 | 61 codes couleur différents répartis dans 4 fichiers, dont des verts et des gris hors palette | Les 6 couleurs de la charte, plus 5 nuances obtenues en les mélangeant entre elles. Seule exception : un rouge réservé aux messages d'erreur des formulaires |
| 03 | Le crème est le fond dominant, le noir chaud sert à la structure | Respecté | Respecté. La couleur du navigateur (`theme-color`) est maintenant le crème |
| 03 | Pas de petit texte en cuivre ou en rose | Le badge du panier était en texte blanc de 12 px sur fond cuivre (contraste 3,5:1, insuffisant) | Badge en crème sur brun (contraste 6:1). Le cuivre n'est plus utilisé que pour les filets et les soulignements |
| 03 | Le cuivre et le rose restent des accents | Le fond animé était dominé par le rose et le cuivre | Le fond animé est surtout nude, avec une touche de rose. Le mouvement est inchangé |
| 04 | Cormorant Garamond pour les titres, Inter pour l'interface | Respecté sur le site public. Le backoffice chargeait DM Sans et Playfair Display depuis Google Fonts | Cormorant Garamond et Inter partout, backoffice compris, depuis les fichiers de polices inclus dans le site. Plus aucun appel à Google Fonts |
| 04 | Boutons et libellés en Inter Medium ou SemiBold | Respecté (graisse 600) | Respecté |
| 02 | Logo « WESKA INK » : ne pas changer l'espacement des lettres, ne pas mélanger les graisses, ne rien ajouter | Logo inventé : « WESKA » en gras, « INK » en maigre, lettres resserrées, avec un ® | Logotype provisoire « WESKA INK » d'un seul tenant, sans effet ni ®, identique sur le site, les e-mails et les justificatifs de vente. Il sera remplacé par le fichier maître dès que tu l'envoies |
| 02 | Version secondaire avec « Temporary Tattoo » | Absente | Ajoutée dans le pied de page |
| 05 / 07 | Filets fins brun ou cuivre, cadres discrets | Respecté pour le menu et les liens | Les emplacements des visuels à venir ont maintenant un filet cuivre fin |
| 09 | Pas d'ombres lourdes ni de dégradés non prévus | Les emplacements des visuels à venir avaient des dégradés rose et cuivre, et les cartes de l'accueil une ombre forte | Aplats nude, crème et brun en alternance. Ombre des cartes réduite de moitié environ |
| 06 | Les visuels doivent représenter le produit fidèlement | Respecté : sans photo, la mention « Visuel à venir » s'affiche, sans fausse image | Inchangé |
| 07 | Icônes au trait, d'épaisseur constante | Respecté (Lucide, trait de 1,6) | Inchangé |
| 07 | Badges courts et utiles | Respecté (« Sélection », « 6 motifs disponibles ») | Inchangé |
| 08 | Site : fond crème, navigation en noir chaud, titres en sérif | Respecté | Respecté |
| 01 | Signature « Change de style, pas de peau. » | Présente dans le titre de l'accueil, la page À propos et les e-mails | Inchangé |

## Composition de l'accueil

La composition (cartes en éventail, badge « 6 motifs disponibles ») et son animation sont restées identiques. Seuls les couleurs, le logo et les ombres ont changé.

## Reste à fournir par la marque (charte § 10)

- Le fichier vectoriel maître du logo (SVG, PDF ou AI). Il donnera les proportions exactes, la taille minimale et la zone de protection.
- La validation des six couleurs, après essais sur écran et en impression.
