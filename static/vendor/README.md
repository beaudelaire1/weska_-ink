# Bibliothèques front embarquées

Tout est servi depuis `static/vendor` : aucune police ni aucun script n'est chargé depuis un CDN.
Les versions sont figées dans `package.json`. Pour en changer :

```
npm ci
npm run vendor      # recopie les fichiers ici à partir de node_modules
```

puis commiter `static/vendor`. Le conteneur Docker n'a pas besoin de Node.

| Dossier | Paquet | Licence | Usage |
| --- | --- | --- | --- |
| `htmx/` | htmx.org 2.0.11 | 0BSD | requêtes partielles (panier, catalogue). SRI : `sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg` |
| `lucide/` | lucide-static 1.74.0 | ISC | sprite d'icônes, via `{% icon "nom" %}` (`core/templatetags/icons.py`). Liste dans `scripts/icons.txt`. |
| `fonts/` | @fontsource-variable/inter 5.3.0, @fontsource/cormorant-garamond 5.3.0 | OFL 1.1 | polices de la charte, sous-ensembles latin et latin-ext. |
