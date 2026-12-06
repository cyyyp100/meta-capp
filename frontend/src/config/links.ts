// config/links.ts — Les adresses sortantes de l'interface, en dur.
//
// Aucune ne vient d'une réponse du serveur ou d'un service distant : une URL
// ouverte par l'app est écrite ici, relue, et passe par le garde des liens
// externes de la coque native (http(s) seulement).

/** Page publique du projet. */
export const PROJECT_PAGE = "https://github.com/cyyyp100/meta-capp";

/** Section « Editions — Local vs Pro » du README : ce que la version Pro ajoute. */
export const PRO_EDITION_URL = `${PROJECT_PAGE}#editions--local-vs-pro`;

/** Politique de confidentialité, versionnée dans le dépôt (`PRIVACY.md`). */
export const PRIVACY_URL = `${PROJECT_PAGE}/blob/main/PRIVACY.md`;

/** FAQ « Revenir à une version précédente » des README : remettre à la main la
 *  copie des données prise avant une mise à jour (nwol/db/backups.py). */
export const ROLLBACK_FAQ_URL = {
  fr: `${PROJECT_PAGE}/blob/main/README.fr.md#revenir-à-une-version-précédente`,
  en: `${PROJECT_PAGE}#going-back-to-an-earlier-version`,
} as const;
