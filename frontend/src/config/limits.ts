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
