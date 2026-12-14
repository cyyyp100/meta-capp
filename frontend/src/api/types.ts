// Types miroir des dicts renvoyés par nwol/services (contrat d'API).

export type TrendCategory = "in_progress" | "to_improve" | "stable";
export type Recommendation = "solid" | "progressing" | "to_review" | "to_improve";

export interface CriterionEntry {
  key: string;
  value: number;
  history: number[];
  delta: number;
}

// Une matière de l'apprenant (nwol/services/subjects.py) : une discipline, née
// d'un document importé, ou une langue, née d'une séance faite dans cette langue.
export type SubjectKind = "discipline" | "language";

export interface SubjectEntry {
  subject: string;
  kind: SubjectKind;
  // Drapeau d'une langue (celui de la page Langues), "" pour une discipline.
  flag: string;
  // Maîtrise mesurée en quiz ; null pour une langue qu'aucun quiz n'a mesurée.
  level: number | null;
  history: number[];
  delta: number;
  updates: number;
  recommendation: Recommendation | null;
  // Langues seulement : séances terminées dans cette langue (module Langues et
  // lectures), et niveau CECR du module — null si la langue n'y a pas été jouée.
  sessions?: number;
  cefr?: string | null;
}

export interface MetacogOverview {
  user: { id: number; name: string };
  sessions_count: number;
  updated_at: string;
  global_score: number;
  trend: { category: TrendCategory; delta: number };
  criteria: CriterionEntry[];
  subjects: SubjectEntry[];
  general_analysis?: string;
  general_analysis_updated_at?: string;
}

export interface Health {
  status: string;
  version: string;
}

/** La base sert-elle (`GET /api/health/database`) ? Sinon, pourquoi : écrite
 *  par une version plus récente de Meta-Capp (`too_new`, B1), ou impossible à
 *  copier avant sa migration (`backup_failed`, B2). */
export type DatabaseState =
  | { state: "ok" }
  | { state: "too_new"; found: number; supported: number; download_url: string }
  | { state: "backup_failed" }
  | { state: "restore_unfinished" }
  | { state: "unavailable" };

export interface DocumentSummary {
  id: number;
  title: string;
  filename: string;
  page_count: number;
  // Page dominante à la dernière fermeture du lecteur : elle bouge seule.
  last_page: number;
  // Marque-page posé par l'élève (schéma v44), un seul par document : le
  // lecteur s'y ouvre. Nul sans marque-page — le lecteur s'ouvre en page 1.
  bookmark_page: number | null;
  subject: string | null;
  last_opened: string;
  // `documents.created_at` : date du PREMIER import, inchangée à la ré-ouverture.
  imported_at: string;
  // "code" = document servi en blocs (lecteur texte), sinon PDF rendu en image.
  extraction_engine?: string | null;
  // Rangement et classification automatique (schéma v26). Miroir exact de
  // services/library._summary : ce dict EST le contrat d'API du document.
  folder_id: number | null;
  summary: string;
  keywords: string[];
  // "none" (jamais tenté) | "pending" (fiche en cours) | "done" | "failed".
  digest_status: string;
  // Fichier déplacé, renommé ou supprimé depuis l'import : la carte et le
  // lecteur proposent « Localiser le fichier » (nwol/services/relink.py).
  file_missing: boolean;
  // Empreinte du contenu — versionne l'URL des pages (`pageImageUrl`). Nulle
  // pour un document importé avant qu'elle existe.
  content_hash: string | null;
  // Dossier où était le fichier (`~` = dossier personnel), seulement s'il est
  // introuvable ; nul pour une copie envoyée par le navigateur.
  last_known_folder: string | null;
}

/** Ce qu'il reste à lire d'un document, à l'allure mesurée de l'élève
 *  (nwol/services/reading_pace.remaining). `scope` dit d'où vient l'allure :
 *  ce document, les documents de même nature, ou un défaut (`measured` faux). */
export interface ReadingRemaining {
  pages: number;
  seconds_per_page: number;
  minutes: number;
  measured: boolean;
  samples: number;
  scope: "document" | "kind" | "default";
}

/** Ctrl/Cmd+F du lecteur, sur tout le document (nwol/services/reader_find) :
 *  combien d'occurrences, sur quelles pages. `query` est la requête PLIÉE.
 *  `searchable` faux : le document n'a pas de texte (PDF scanné). */
export interface FindSummary {
  query: string;
  total: number;
  pages: { page: number; count: number }[];
  searchable: boolean;
  too_short: boolean;
}

/** Les occurrences d'une page : pour un PDF, une liste de rects (points PDF,
 *  origine haut-gauche, un par ligne) PAR occurrence ; pour un fichier de code,
 *  des plages [début, fin) en unités UTF-16 du texte du bloc. */
export interface FindOnPage {
  page: number;
  rects?: number[][][];
  ranges?: [number, number][];
  truncated: boolean;
}

/** La carte « Reprendre » (GET /api/library/resume) : le document de la
 *  dernière séance qui a lu quelque chose, sinon le plus récent. */
export interface ResumePayload {
  document: DocumentSummary | null;
  remaining: ReadingRemaining | null;
}

/** Réponse de « Localiser le fichier » : le document relié, et les AUTRES
 *  documents introuvables retrouvés au même endroit. */
export interface RelinkResult {
  ok: boolean;
  document: DocumentDetail;
  relinked: number[];
}

/** Nœud de l'arbre de dossiers de la bibliothèque. */
export interface FolderNode {
  id: number;
  name: string;
  parent_id: number | null;
  position: number;
  /** Documents directement dans ce dossier. */
  doc_count: number;
  /** Documents du sous-arbre — ce qu'affiche une ligne repliée. */
  total_count: number;
  children: FolderNode[];
}

/** Bloc de contenu d'une page servie en blocs. */
export interface ReaderBlock {
  id: string;
  type: "heading" | "paragraph" | "formula" | "figure" | "table" | "remark" | "code";
  page: number;
  reading_order: number;
  text?: string;
  latex?: string;
  markdown?: string;
  level?: number;
  image_name?: string;
  asset_name?: string;
  bbox?: number[];
  metadata: {
    reader_hidden?: boolean;
    contains_inline_math?: boolean;
    is_caption?: boolean;
    [key: string]: unknown;
  };
}

/** Proposition de la relecture hebdomadaire de Clikoda (GET /api/flashcards/suggestions).
 *  Rien n'est appliqué sans l'élève. */
export interface FlashcardSuggestion {
  card_id: number;
  /** La carte telle qu'elle est. */
  front: string;
  back: string;
  /** « fix » : une version corrigée ; « remove » : la carte renvoie à un
   *  contexte absent (passage, figure, exemple du document) que rien sur elle
   *  ne rétablit — Clikoda propose de la supprimer. */
  kind: "fix" | "remove";
  suggested_front: string | null;
  suggested_back: string | null;
  reason: string;
  checked_at: string;
}

export interface Flashcard {
  id: number;
  front: string;
  back: string;
  tags: string[];
  difficulty: number;
  source: string;
  document_title: string | null;
  chapter_title: string | null;
  /** Prononciation d'une carte de vocabulaire de langue (jamais dans `back`, qui reste la réponse). */
  pronunciation?: string | null;
  /** Face écrite dans la langue apprise, celle qu'accompagne la prononciation (null sans prononciation). */
  pronunciation_side?: "front" | "back" | null;
  /** Le passage d'où vient la carte, créée depuis une sélection du lecteur (B8). */
  source_page?: number | null;
  source_quote?: string | null;
}

export interface Chapter {
  title: string;
  [key: string]: unknown;
}

export interface DocumentDetail extends DocumentSummary {
  page_sizes_pts: [number, number][];
  chapters: Chapter[];
}

export interface QuizQuestion {
  id: number;
  question: string;
  choices: string[] | null;
  answer: string;
  /** Type pédagogique hérité de la lecture : pilote le widget de réponse. */
  question_type?: string;
  category: string;
  document?: string | null;
  document_id?: number | null;
  chapter_title?: string | null;
  source: string;
}

/** Verdict d'une réponse. « partial » n'existe que pour les réponses rédigées. */
export type QuizVerdict = "correct" | "partial" | "incorrect";

// Correction d'une réponse de quiz (POST /api/quiz/evaluate).
export interface QuizEvaluation {
  /** "" quand la correction n'a pas pu être rendue (cf. `graded`). */
  verdict: QuizVerdict | "";
  /** Poids de la réponse dans le score de session (1 / 0.5 / 0). */
  score: number;
  feedback: string;
  hint: string;
  completion: string;
  expected_answer: string;
  /** false = LLM indisponible : l'UI repasse à l'auto-évaluation. */
  graded: boolean;
  /** Ce que le LLM a lu de la réponse au-delà du verdict ; null pour un verdict
   *  objectif. Renvoyés tels quels à l'enregistrement de la séance. */
  signals?: QuizSignals | null;
}

/** Signaux d'une réponse rédigée corrigée par le LLM (bornés par le serveur). */
export interface QuizSignals {
  metacog_signals: Record<string, number>;
  curiosity_signals: Record<string, boolean>;
  creativity_signals: Record<string, boolean | number>;
}

// Matière du sélecteur de quiz : une matière de l'apprenant — la même liste que
// le profil —, avec son nombre de questions jouables (0 : pas encore jouable).
export interface QuizSubject {
  subject: string;
  kind: SubjectKind;
  flag: string;
  count: number;
}

// Bornes de la longueur de session : le champ numérique les applique, le
// serveur re-borne ce qui arrive (`clamp_quiz_length`).
export interface QuizOptions {
  default_length: number;
  min_length: number;
  max_length: number;
}

// Cours recommandé en fin de session (document à relire pour se renforcer).
// Cours de la bibliothèque à renforcer : calculé par le serveur depuis les
// questions de lecture manquées (jamais proposé par le LLM), donc toujours ouvrable.
export interface QuizCourse {
  document_id: number;
  title: string;
  subject: string;
  chapters: string[];
  answered: number;
  missed: number;
}

// Réglages figés au lancement d'une session : ils cadrent l'analyse de fin.
export interface QuizSessionSettings {
  mode: "subject" | "multi";
  subject: string | null;
  topic: string | null;
}

// Analyse LLM de fin de session de quiz + cours à renforcer.
export interface QuizAnalysis {
  analysis: string;
  weak_subjects: string[];
  courses_to_review: QuizCourse[];
}

// Entrée d'historique d'une réponse de quiz : envoyée à l'analyse de fin de
// session, et enregistrée avec la séance (POST /api/quiz/session) pour en tracer
// la courbe de jauges.
export interface QuizAnswerRecord {
  question_id?: number | null;
  question: string;
  question_type?: string;
  user_answer: string;
  verdict: QuizVerdict;
  score: number;
  category: string;
  source: string;
  document: string | null;
  document_id: number | null;
  chapter_title: string | null;
  /** false : verdict de l'apprenant (auto-évaluation hors ligne, « je ne sais pas »). */
  graded?: boolean;
  /** De l'affichage de la question à la réponse (la correction n'y compte pas). */
  response_time_ms?: number | null;
  signals?: QuizSignals | null;
}

// Séance de quiz enregistrée : `session_id` rattache ensuite le bilan et la clôture.
export interface QuizSessionRecord {
  session_id: number | null;
  metrics: { questions_answered: number; success_rate: number; duration_s: number };
}

export interface Highlight {
  quote?: string;
  text?: string;
  purpose?: "key" | "explain" | "reference";
}

/** Ancrage texte d'un surlignage sur une page servie en blocs. */
export interface HighlightAnchor {
  block_id: string;
  start: number;
  end: number;
}

// Prise de notes (schéma v45) : vocabulaires FERMÉS, ceux de
// config/settings.py (ANNOTATION_COLORS, ANNOTATION_STYLES).
export type AnnotationColor =
  | "yellow"
  | "orange"
  | "red"
  | "pink"
  | "violet"
  | "blue"
  | "cyan"
  | "green"
  | "lime"
  | "gray";
export type AnnotationStyle = "highlight" | "underline" | "strike" | "outline";

/** Étiquette de l'élève, globale à tous ses documents. */
export interface AnnotationLabel {
  id: number;
  /** Étiquette semée (« important », « definition »…) ; null : créée par l'élève. */
  preset: string | null;
  /** null : le nom traduit du preset, qui suit la langue de l'interface. */
  name: string | null;
  color: AnnotationColor;
  position: number;
  /** Éléments qui la portent, tous documents confondus. */
  usage: number;
}

// Surlignage persistant (mémorisé en base, rechargé à l'ouverture du PDF).
export interface SavedHighlight {
  id: number;
  page: number;
  quote: string;
  rects: number[][];
  /** Ancienne couleur (v20), historique : l'étiquette la remplace. */
  color: string;
  // Présent pour les documents reconstruits (rects vides dans ce cas).
  anchor?: HighlightAnchor | null;
  /** null : sans étiquette (supprimée) — couleur neutre. */
  label_id: number | null;
  style: AnnotationStyle;
  note: string | null;
  created_at?: string;
  updated_at?: string;
}

/** `GET /api/annotations/labels` : les étiquettes, et les bornes de
 *  config/settings.py que l'interface applique avant d'envoyer. */
export interface AnnotationLabelsPayload {
  labels: AnnotationLabel[];
  name_max: number;
  max_labels: number;
  default_color: AnnotationColor;
}

/** Post-it (posé sur la page) ou signet (un par page). */
export interface ReaderNote {
  id: number;
  document_id: number;
  page: number;
  kind: "sticky" | "signet";
  /** Points PDF, origine haut-gauche ; null pour un signet ou un fichier de code. */
  x: number | null;
  y: number | null;
  body: string;
  label_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentAnnotations {
  highlights: SavedHighlight[];
  notes: ReaderNote[];
}

// Mot du calque de texte : [x0, y0, x1, y1, "mot"] en points PDF.
export type PageWord = [number, number, number, number, string];

export interface SessionMetrics {
  session_id: number;
  duration_s: number;
  pages_read: number;
  questions_answered: number;
  correct: number;
  success_rate: number;
  /** Pauses prises pendant la lecture (déjà retirées de `duration_s`). */
  pauses?: number;
  pause_s?: number;
  /** Combien suivaient une recommandation de Clikoda (services/pause.py). */
  pauses_after_recommendation?: number;
  /** Les questions FIXES du sas (deux) : affichées immédiatement. */
  reflection_questions: string[];
}

export interface SessionAnalysis {
  /** Bilan qualitatif de Clikoda ("" si le LLM est indisponible). */
  analysis: string;
  /** 3e question de réflexion, générée pour cette session. Jamais vide. */
  question: string;
}
