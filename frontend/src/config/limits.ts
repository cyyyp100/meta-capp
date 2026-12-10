// config/limits.ts — Les bornes du frontend face aux entrées hostiles (lot B, B5).
//
// Le pendant de la section « Entrées hostiles » de `nwol/config/settings.py` :
// un texte de carte, de résumé ou de réponse de Clikoda peut venir du modèle,
// qui recopie le PDF, ou d'une sauvegarde restaurée. Chaque borne a son test
// sur une entrée hostile (features/reader/renderMath.test.ts).

/**
 * Formule la plus longue confiée à KaTeX. Au-delà, elle s'affiche telle
 * qu'écrite. Mesuré : sans macro définie, une formule de 6 000 caractères se
 * rend en moins de 20 ms ; les formules d'un cours tiennent en quelques
 * centaines.
 */
export const MATH_FORMULA_MAX_CHARS = 3000;

/**
 * Expansions de macros permises par formule (`maxExpand` de KaTeX, fixé ici
 * plutôt que laissé à la valeur par défaut d'une version future).
 */
export const MATH_MAX_EXPAND = 1000;

/**
 * Flashcard depuis une sélection (B8) — copies des bornes du serveur
 * (`SELECTION_CARD_*` de `nwol/config/settings.py`), qui les applique de toute
 * façon : l'interface coupe le passage et limite les champs avant l'envoi.
 */
export const SELECTION_CARD_QUOTE_MAX_CHARS = 1500;
export const SELECTION_CARD_FIELD_MAX_CHARS = 400;
export const SELECTION_CARD_MAX_CARDS = 3;

/**
 * Centres d'intérêt de l'accueil d'une langue (B9) — copies de
 * `LANG_INTERESTS_MAX` et `LANG_INTEREST_MAX_CHARS` (`nwol/config/settings.py`),
 * que le serveur applique de toute façon.
 */
export const LANG_INTERESTS_MAX = 8;
export const LANG_INTEREST_MAX_CHARS = 40;

/**
 * « Retrouvailles » (lot J) — copie de `LANG_REUNION_ANSWER_MAX_CHARS`
 * (`nwol/config/settings.py`), que le serveur applique de toute façon : le
 * champ de réponse ne prend pas plus.
 */
export const LANG_REUNION_ANSWER_MAX_CHARS = 60;
