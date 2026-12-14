import { useCallback, useEffect, useLayoutEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import {
  Coffee,
  CornerDownLeft,
  Lightbulb,
  Maximize2,
  PanelRight,
  Target,
  X,
} from "lucide-react";
import { Rnd } from "react-rnd";

import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { api } from "../../api/client";
import { wsTokenSuffix } from "../../api/security";
import { AutoGrowTextarea } from "../../components/AutoGrowTextarea";
import { useT } from "../../i18n";
import { useLlmStatus } from "../shell/useLlmStatus";
import type { ReadingPause } from "../session/PauseSas";
import type { WarmUpTiming } from "../session/WarmUp";
import { AnswerInput } from "../questions/AnswerInput";
import { QuestionStem } from "../questions/QuestionStem";
import { QuestionTypeBadge } from "../questions/QuestionTypeBadge";
import { ReflectionBadge, VerdictBadge } from "../questions/VerdictBadge";
import { ClikodaHead } from "./ClikodaHead";
import { DEMO_BEATS, DEMO_QUESTION, DEMO_QUOTES, DEMO_THINKING_MS, type DemoBeat } from "./demoScript";
import { onEngagement } from "./engagement";
import { renderMathToHtml } from "./renderMath";
import { MathText } from "../../components/MathText";
import { FULL_MODE, useCurrentReadingMode } from "../readingModes/useReadingModes";
import { ShareDialog } from "../share/ShareDialog";

/** Ce que le serveur dit de l'Intensif après une réponse (lot G). */
export interface IntensiveProgressEvent {
  page: number;
  rank: number;
  status?: "valid" | "review";
  // La validation n'a pas pu être enregistrée : l'unité reste à valider.
  error?: boolean;
  attempts?: number;
  can_skip?: boolean;
}

interface QaFeedback {
  verdict: string;
  feedback: string;
  hint?: string;
  /** Question réflexive : pas de bonne ni de mauvaise réponse, la réflexion est notée. */
  noWrongAnswer?: boolean;
}

/**
 * Une question de Clikoda, DANS le fil, à sa place chronologique. C'est le même
 * encadré qui se répond (question en jeu), qui se corrige, et qui reste
 * ensuite comme trace : ce qui vient après — une autre question, une
 * conversation — s'écrit à la suite, jamais au-dessus. Un seul encadré est
 * « en jeu » à la fois (`liveQaId`) ; les autres sont en lecture seule.
 */
interface QaRecord {
  id: number;
  question: string;
  type: string;
  choices: string[] | null;
  mask: QaMask | null;
  /** Conseil de régulation de séance (`session_hint`), vide la plupart du temps. */
  hint?: string;
  /** Page-contexte de la question. */
  page: number;
  /** Réponse envoyée à la correction — vide tant qu'on n'a pas répondu. */
  answer: string;
  /** Verdict et correction ; null tant que Clikoda n'a pas corrigé. */
  feedback: QaFeedback | null;
  /** Signalée « Question incorrecte » : retirée, elle ne compte plus (B7). */
  flagged?: boolean;
}

interface Message {
  role: "user" | "assistant" | "system" | "qa";
  text: string;
  /** Renseigné pour `role === "qa"` : l'encadré de question. */
  qa?: QaRecord;
  /** Question de l'élève : les extraits de la page joints à cette question-là. */
  context?: { page: number; text: string }[];
}

interface Highlight {
  quote?: string;
  text?: string;
  purpose?: "key" | "explain" | "reference";
}

/** Passage à cacher dans la page pendant un rappel libre. */
export interface QaMask {
  quote: string;
  placeholder?: string;
}

/** Pause proposée par Clikoda (intervention `suggest_pause`), pas encore prise. */
interface Pause {
  message: string;
  minutes: number;
}

const MODES = ["discret", "normal", "coach"] as const;

// Disposition de la zone de discussion, mémorisée entre sessions.
type Layout = "float" | "dockRight";
type Rect = { x: number; y: number; width: number; height: number };
const DOCK_TOP = 56; // hauteur de la barre flottante du lecteur
// Cadence max. du signal « engaged » (miroir de settings.ATTENTION_ENGAGED_REPORT_S).
const ENGAGED_REPORT_MS = 10_000;
const LS_RECT = "clikoda:panelRect";
const LS_LAYOUT = "clikoda:layout";
const LS_DOCKW = "clikoda:dockWidth";
const LS_BUBBLE = "clikoda:bubblePos";

/** Ramène une position mémorisée dans la fenêtre courante.
 *
 *  Les positions sont écrites au pixel où on a lâché le panneau, dans la
 *  fenêtre d'alors. Rouvrir l'application plus petite — sortie du plein écran,
 *  écran externe débranché — replaçait la bulle au-delà du bord : invisible,
 *  et surtout hors du cadre du lecteur, qu'elle allongeait d'autant. */
function clampToWindow(rect: Rect): Rect {
  const margin = 12;
  return {
    ...rect,
    x: Math.min(Math.max(rect.x, margin), Math.max(margin, window.innerWidth - rect.width - margin)),
    y: Math.min(Math.max(rect.y, margin), Math.max(margin, window.innerHeight - rect.height - margin)),
  };
}

function loadRect(key: string, fallback: Rect): Rect {
  try {
    const raw = localStorage.getItem(key);
    if (raw) {
      const o = JSON.parse(raw);
      if (typeof o?.x === "number" && typeof o?.width === "number") return clampToWindow(o);
    }
  } catch {
    /* ignore */
  }
  return fallback;
}
function save(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* ignore */
  }
}

export function ClikodaPanel({
  docId,
  currentPage,
  sessionId,
  onHighlights,
  contextChips,
  onRemoveContextChip,
  onContextConsumed,
  onGatedChange,
  onMask,
  onZone,
  onGoToPage,
  pageCount,
  demo = false,
  reading = false,
  warmup = [],
  ended = false,
  paused = null,
  onPauseRequest,
  onDemoReady,
  onDockChange,
  onIntensiveReady,
  onIntensiveProgress,
}: {
  docId: number;
  currentPage: number;
  sessionId?: number | null;
  onHighlights?: (items: Highlight[], page: number) => void;
  contextChips?: { id: number; page: number; text: string }[];
  onRemoveContextChip?: (id: number) => void;
  /** Les extraits sont partis avec une question : le lecteur vide sa liste. */
  onContextConsumed?: () => void;
  onGatedChange?: (active: boolean, page?: number) => void;
  /** Passage à cacher dans la page (rappel libre), null pour le redécouvrir. */
  onMask?: (mask: QaMask | null, page: number) => void;
  /**
   * Zone précise de la page visée par la question (citation), null quand la
   * carte se referme. Le lecteur la retrouve sur la page et la cadre entière.
   */
  onZone?: (quote: string | null, page: number) => void;
  /** Clic sur une référence de page (« p.29 ») dans une réponse : le lecteur y va. */
  onGoToPage?: (page: number) => void;
  /** Nombre de pages du document : borne les références cliquables. */
  pageCount?: number;
  /**
   * Séance de démonstration de la visite guidée : AUCUN WebSocket n'est ouvert
   * et le contenu affiché est écrit d'avance (`demoScript.ts`). C'est ce qui
   * garantit que la visite n'écrit rien et ne dépend pas d'Ollama.
   */
  demo?: boolean;
  /**
   * Le sas d'entrée est franchi : la lecture commence. Le WebSocket, lui, est
   * ouvert dès l'arrivée sur le document ; c'est ce signal, pas l'ouverture,
   * qui fait partir le warm-up avant la première question de Clikoda.
   */
  reading?: boolean;
  /**
   * Le rythme de la révision éclair du sas d'entrée (temps par face), remis au
   * serveur avec `start_reading` : Clikoda le juge (services/warmup.py).
   */
  warmup?: WarmUpTiming[];
  /**
   * La session est terminée (« Terminer ») : le WebSocket se ferme tout de
   * suite, pendant que le sas de sortie recouvre le lecteur. Côté serveur, la
   * déconnexion coupe la génération en vol, arrête le ticker (plus
   * d'intervention enfilée, plus de dérive d'attention pendant que l'étudiant
   * écrit ses réflexions) et persiste le temps passé par page. Définitif : le
   * repasser à false rouvrirait un socket sur une séance close.
   */
  ended?: boolean;
  /**
   * La lecture est en pause (écran de pause du lecteur) : le serveur fige tout
   * — ni observation, ni intervention, ni horloge — et le panneau cesse
   * d'envoyer présence, gestes et page visible jusqu'à la reprise.
   */
  paused?: ReadingPause | null;
  /** « Faire une pause » sur la carte de Clikoda : le lecteur ouvre l'écran de pause. */
  onPauseRequest?: (minutes: number) => void;
  /** Rend à la visite de quoi jouer les répliques, tant que le panneau vit. */
  onDemoReady?: (controls: { openPanel: () => void; play: (beat: DemoBeat) => void } | null) => void;
  /**
   * Largeur que le panneau ANCRÉ à droite retire au lecteur (0 : fermé ou
   * flottant). Le lecteur centre ses bandeaux dans ce qui reste.
   */
  onDockChange?: (width: number) => void;
  /** Intensif (lot G) : rend au lecteur de quoi demander la question d'une
   *  unité et dire « Je bloque », tant que le socket est ouvert. */
  onIntensiveReady?: (controls: { ask: (page: number, rank: number) => void; stuck: () => void } | null) => void;
  /** Intensif : l'avancement renvoyé par le serveur (unité validée, essais). */
  onIntensiveProgress?: (event: IntensiveProgressEvent) => void;
}) {
  const t = useT();
  // Clikoda démarre fermé : l'utilisateur (ou une intervention) l'ouvre au besoin.
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  // L'attente que le serveur annonce pour la demande en cours, en secondes —
  // son budget TOTAL, un « au plus » (services/llm_models.wait_estimate_s).
  // null : rien à annoncer, la machine répond vite. Jamais recalculée ici.
  const [wait, setWait] = useState<number | null>(null);
  // « Annuler » vient d'être cliqué : l'erreur d'annulation que le serveur
  // renverra ensuite n'a rien à ajouter au fil.
  const cancelledRef = useRef(false);
  const [connected, setConnected] = useState(false);
  // Mode de lecture (lot D) : ses drapeaux décident de « Quiz-moi » et du
  // sélecteur de sous-mode. La visite guidée garde tout.
  const readingMode = useCurrentReadingMode();
  const modeFlags = demo ? FULL_MODE : readingMode.flags;
  // Sous-mode : celui que l'élève vient de choisir, sinon celui qu'il avait
  // gardé (préférence `assistant_submode`) — il repartait sur « normal ».
  const [chosenMode, setMode] = useState<(typeof MODES)[number] | null>(null);
  const remembered = MODES.find((m) => m === readingMode.submode);
  const mode = chosenMode ?? remembered ?? "normal";
  const submodes = MODES.filter((m) => modeFlags.submodes.includes(m));
  // L'encadré de question en jeu (à répondre, puis à clore) ; les encadrés
  // eux-mêmes vivent dans `messages`, à leur place dans le fil.
  const [liveQaId, setLiveQaId] = useState<number | null>(null);
  const qaSeq = useRef(0);
  const [qaDraft, setQaDraft] = useState("");
  // Flashcards demandées depuis une réponse du fil, par index de message :
  // un « + Flashcard » ne part qu'une fois — ni pendant que la précédente se
  // crée, ni une fois créée. Le serveur refuse de toute façon le doublon,
  // mais le bouton ne doit pas non plus laisser croire qu'il le ferait.
  const [flashcardState, setFlashcardState] = useState<Record<number, "pending" | "done">>({});
  // Question automatique bloquante : verrouille le scroll du lecteur (cf. onGatedChange).
  const [gated, setGated] = useState(false);
  // Clikoda inspecte la page (décide d'intervenir) -> la bulle se tourne vers le PDF.
  const [scanning, setScanning] = useState(false);
  // Pause recommandée : une carte qu'on peut prendre, pas une phrase de plus
  // dans le fil. La prendre ouvre l'écran de pause du lecteur (`onPauseRequest`).
  const [pause, setPause] = useState<Pause | null>(null);

  // Disposition / taille de la zone de discussion (libre + presets), persistées.
  const floatDefault: Rect = { x: Math.max(20, window.innerWidth - 640), y: Math.max(20, window.innerHeight - 560), width: 360, height: 480 };
  // Visite guidée : Clikoda est ancrée à droite, point. Les sept étapes qui la
  // commentent désignent tour à tour son corps, son sélecteur de mode, ses
  // raccourcis et sa carte de question ; un panneau flottant, à une position
  // héritée d'une séance précédente et déplaçable d'un glissé, ferait sauter
  // ces découpes d'une étape à l'autre. Le réglage de l'utilisateur n'est pas
  // écrasé pour autant : en démonstration, on ne le relit ni ne l'écrit.
  const [layout, setLayout] = useState<Layout>(() =>
    demo ? "dockRight" : localStorage.getItem(LS_LAYOUT) === "dockRight" ? "dockRight" : "float",
  );
  const [floatRect, setFloatRect] = useState<Rect>(() => loadRect(LS_RECT, floatDefault));
  const [dockWidth, setDockWidth] = useState<number>(() => Number(localStorage.getItem(LS_DOCKW)) || 380);
  const [parentSize, setParentSize] = useState({ w: window.innerWidth, h: window.innerHeight });
  const panelRef = useRef<HTMLDivElement>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const pageRef = useRef(currentPage);
  pageRef.current = currentPage;
  const onHighlightsRef = useRef(onHighlights);
  onHighlightsRef.current = onHighlights;
  const onGatedChangeRef = useRef(onGatedChange);
  onGatedChangeRef.current = onGatedChange;
  const onMaskRef = useRef(onMask);
  onMaskRef.current = onMask;
  const onZoneRef = useRef(onZone);
  onZoneRef.current = onZone;
  const contextChipsRef = useRef(contextChips);
  contextChipsRef.current = contextChips;
  const gatedRef = useRef(false);
  gatedRef.current = gated;
  const pausedRef = useRef(paused);
  pausedRef.current = paused;
  const sessionIdRef = useRef(sessionId);
  sessionIdRef.current = sessionId;
  const warmupRef = useRef(warmup);
  warmupRef.current = warmup;
  // Page-contexte de la question bloquante : le lecteur y revient si la
  // réponse est fausse, après avoir été libéré le temps de la correction.
  const gatedPageRef = useRef<number | undefined>(undefined);
  // Miroirs de l'état Q&R pour les gestionnaires du socket (fermetures figées).
  const liveQaIdRef = useRef<number | null>(null);
  liveQaIdRef.current = liveQaId;
  // La dernière question corrigée : la seule que « Question incorrecte » peut
  // retirer (le serveur ne connaît qu'elle, B7). Encadré en jeu ou déjà clos.
  const [flaggableQaId, setFlaggableQaId] = useState<number | null>(null);
  const messagesRef = useRef<Message[]>([]);
  messagesRef.current = messages;
  const bodyRef = useRef<HTMLDivElement>(null);

  function setGatedState(active: boolean, page?: number) {
    setGated(active);
    if (active) gatedPageRef.current = page;
    onGatedChangeRef.current?.(active, page);
  }

  function applyMask(mask: QaMask | null) {
    onMaskRef.current?.(mask, pageRef.current);
  }

  /** L'encadré en jeu, s'il y en a un (lu depuis le miroir : les gestionnaires
   *  du socket vivent dans une fermeture figée). */
  function liveQa(): QaRecord | undefined {
    const id = liveQaIdRef.current;
    if (id === null) return undefined;
    return messagesRef.current.find((m) => m.qa?.id === id)?.qa;
  }

  function patchQa(id: number, patch: Partial<QaRecord>) {
    setMessages((m) => m.map((msg) => (msg.qa?.id === id ? { ...msg, qa: { ...msg.qa, ...patch } } : msg)));
  }

  /** Une nouvelle question entre dans le fil, à la suite, et devient celle en jeu.
   *  La précédente — répondue ou non — y reste telle quelle, en lecture seule. */
  /** Délégation : les liens `data-page-ref` sont injectés par renderMathToHtml. */
  function handlePageRefClick(e: ReactMouseEvent<HTMLDivElement>) {
    const target = (e.target as HTMLElement).closest<HTMLElement>("[data-page-ref]");
    if (!target) return;
    e.preventDefault();
    const page = Number(target.dataset.pageRef);
    if (Number.isFinite(page) && page >= 1) onGoToPage?.(page);
  }

  function openQa(record: Omit<QaRecord, "id" | "answer" | "feedback">) {
    const id = ++qaSeq.current;
    setMessages((m) => [...m, { role: "qa", text: record.question, qa: { ...record, id, answer: "", feedback: null } }]);
    setLiveQaId(id);
    liveQaIdRef.current = id;
    setQaDraft("");
  }

  /** Fin de partie pour l'encadré en jeu : il reste dans le fil, mais ne se
   *  joue plus (plus de champ, plus de boutons). */
  function endQa() {
    setLiveQaId(null);
    liveQaIdRef.current = null;
  }

  /**
   * Clikoda a fini de réfléchir. Le lecteur avait été rendu le temps de la
   * réflexion : si une question bloquante est toujours en jeu, il revient se
   * caler sur sa zone ; s'il n'y a plus rien à répondre (la nouvelle question
   * n'est pas arrivée), le verrou n'a plus d'objet et tombe.
   */
  function restoreGate() {
    if (!gatedRef.current) return;
    if (liveQaIdRef.current !== null) onGatedChangeRef.current?.(true, gatedPageRef.current);
    else setGatedState(false);
  }

  /** Le lecteur est rendu le temps que Clikoda corrige ou prépare la question
   *  suivante — on peut relire la page, défiler, zoomer. Le verrou, lui, reste
   *  armé (`gated`) : cf. restoreGate. Pas pendant une question libre posée
   *  dans la barre du bas : celle-ci ne débloque rien (on peut de toute façon
   *  remonter relire sous le verrou). */
  function releaseWhileThinking() {
    if (gatedRef.current) onGatedChangeRef.current?.(false);
  }

  function closeQa() {
    endQa();
    applyMask(null);
    onZoneRef.current?.(null, pageRef.current);
  }

  /** « Question incorrecte » (B7) : la dernière question corrigée est retirée
   *  côté serveur — question, réponses, flashcard automatique, effet sur les
   *  jauges. L'encadré reste dans le fil, marqué retiré. */
  function flagQa() {
    const id = flaggableQaId;
    if (id === null || !sendRaw({ type: "flag_question" })) return;
    patchQa(id, { flagged: true });
    setFlaggableQaId(null);
  }

  useEffect(() => {
    setMessages([{ role: "assistant", text: t("clikoda.welcome") }]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Ollama répond-il, et avec quel modèle ? La pastille ne le savait pas : elle
  // ne reflétait que le WebSocket du lecteur, et restait verte avec Clikoda
  // éteinte. ⚠️ Pas de requête en démonstration : la visite guidée vit SANS
  // WebSocket (`connected = true` plus bas), et rien n'y doit s'alarmer.
  const { data: llm } = useLlmStatus(!demo);
  const llmOk = demo || llm === undefined || llm.available;
  const noticeSent = useRef(false);
  useEffect(() => {
    // Un mot dans le fil, une fois, quand il n'y a tout simplement pas de
    // modèle : c'est le premier lancement d'une machine neuve, et se taire
    // serait exactement le défaut qu'on corrige.
    if (demo || noticeSent.current) return;
    if (llm?.reason !== "model_missing" && llm?.reason !== "no_model") return;
    noticeSent.current = true;
    setMessages((m) => [...m, { role: "assistant", text: t("clikoda.model_missing") }]);
  }, [demo, llm?.reason, t]);

  useEffect(() => {
    // Séance de démonstration : PAS de connexion. C'est la garantie centrale de
    // la visite — sans WebSocket, il n'y a ni jauges, ni questions enregistrées,
    // ni dérive d'attention, donc rien qui puisse atteindre le profil.
    if (demo) {
      setConnected(true);
      return;
    }
    // Session close : le nettoyage de l'effet précédent a fermé le socket, on
    // n'en rouvre pas — Clikoda n'a plus rien à faire pour ce lecteur.
    if (ended) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/api/reader/${docId}/stream${wsTokenSuffix()}`);
    ws.onopen = () => setConnected(true);
    ws.onclose = () => setConnected(false);
    ws.onmessage = (e) => {
      const evt = JSON.parse(e.data);
      if (evt.type === "scanning") {
        setScanning(!!evt.active);
        return;
      }
      if (evt.type === "loading") {
        // Republié quand la tâche sort de la file : la machine a pu se révéler
        // plus lente entre-temps (calibrage du démarrage).
        setWait(typeof evt.estimate_s === "number" ? evt.estimate_s : null);
        return;
      }
      if (evt.type === "error" && evt.cancelled) {
        // Une demande annulée n'est pas une panne : pas de « ⚠️ ».
        setBusy(false);
        settleIntensive();
        if (!cancelledRef.current) setMessages((m) => [...m, { role: "system", text: evt.message || t("clikoda.cancelled") }]);
        cancelledRef.current = false;
        restoreGate();
        return;
      }
      if (evt.type === "answer") {
        setBusy(false);
        setMessages((m) => [...m, { role: "assistant", text: evt.answer || "(réponse vide)" }]);
        if (Array.isArray(evt.highlights) && evt.highlights.length) {
          onHighlightsRef.current?.(evt.highlights, pageRef.current);
        }
        restoreGate();
      } else if (evt.type === "error") {
        setBusy(false);
        settleIntensive();
        setMessages((m) => [...m, { role: "assistant", text: `⚠️ ${evt.message || "Erreur"}` }]);
        restoreGate();
      } else if (evt.type === "intervention") {
        if (evt.kind === "suggest_pause") {
          setPause({
            message: evt.message || "",
            // La durée vient du serveur (config/settings.py), jamais de l'UI.
            minutes: Number(evt.pause_minutes) > 0 ? Number(evt.pause_minutes) : 5,
          });
          setOpen(true);
          return;
        }
        const text = [evt.message, evt.question].filter(Boolean).join("\n\n");
        if (text) {
          setOpen(true);
          setMessages((m) => [...m, { role: "assistant", text }]);
        }
        if (Array.isArray(evt.highlights) && evt.highlights.length) {
          onHighlightsRef.current?.(evt.highlights, pageRef.current);
        }
      } else if (evt.type === "system") {
        setMessages((m) => [...m, { role: "system", text: evt.message }]);
      } else if (evt.type === "qa_question" || evt.type === "gated_question") {
        setBusy(false);
        settleIntensive();
        const page = Number(evt.page) > 0 ? Number(evt.page) : pageRef.current;
        // La question précédente, si elle était encore en jeu, reste dans le
        // fil telle quelle ; la nouvelle s'écrit à la suite.
        openQa({
          question: evt.question || "",
          choices: evt.choices ?? null,
          type: evt.question_type || "open",
          mask: evt.mask?.quote ? evt.mask : null,
          hint: evt.session_hint || "",
          page,
        });
        // Rappel libre : le passage disparaît de la page le temps de répondre.
        applyMask(evt.mask?.quote ? evt.mask : null);
        // Zone visée : le lecteur la cadre entière (et y reste, verrouillé ou non).
        onZoneRef.current?.(evt.zone?.quote || null, page);
        setOpen(true);
        // Question automatique : verrouille le scroll sur la page-contexte. Une
        // question de reprise (« Réessayer » après une réponse fausse) arrive
        // sans le drapeau mais prolonge le même blocage : le lecteur, rendu le
        // temps de la génération, revient se caler dessus.
        if (evt.type === "gated_question" || gatedRef.current) setGatedState(true, page);
      } else if (evt.type === "qa_feedback") {
        setBusy(false);
        // Question réflexive : pas de mauvaise réponse — elle se clôt comme une
        // bonne réponse, verrou levé, avec « réflexion notée » pour tout verdict.
        const reflective = Boolean(evt.no_wrong_answer);
        if (liveQaIdRef.current !== null) {
          patchQa(liveQaIdRef.current, {
            feedback: {
              verdict: evt.verdict || "",
              feedback: evt.feedback || "",
              hint: evt.hint || "",
              noWrongAnswer: reflective,
            },
          });
        }
        setFlaggableQaId(liveQaIdRef.current);
        // La réponse est donnée : on rend le passage masqué.
        applyMask(null);
        if (Array.isArray(evt.highlights) && evt.highlights.length) {
          onHighlightsRef.current?.(evt.highlights, pageRef.current);
        }
        if (evt.flashcard_created) {
          setMessages((m) => [...m, { role: "system", text: t("clikoda.fc_auto_created") }]);
        }
        if (gatedRef.current) {
          // Idée principale présente -> fin du verrouillage. Sinon, le lecteur
          // — libéré le temps de la correction — revient se caler sur la zone.
          if (reflective || evt.verdict === "correct" || evt.verdict === "partial") setGatedState(false);
          else onGatedChangeRef.current?.(true, gatedPageRef.current);
        }
        // Réponse juste : rien à reprendre, la lecture enchaîne sans passer par
        // « Terminer ». L'encadré reste dans le fil avec sa correction, en
        // lecture seule, et la zone cadrée est rendue au lecteur. Une réponse
        // partielle ou fausse garde ses boutons : il y a encore une suite à choisir.
        if (reflective || evt.verdict === "correct") closeQa();
      } else if (evt.type === "intensive_progress") {
        // Intensif : l'unité est validée (ou « à revoir »), ou un essai de plus.
        if (evt.status) intensiveUnitRef.current = null;
        onIntensiveProgressRef.current?.(evt as IntensiveProgressEvent);
      } else if (evt.type === "question_flagged") {
        if (!evt.removed) return;
        const text = evt.flashcard_removed
          ? `${t("clikoda.question_flagged")} ${t("clikoda.question_flagged_card")}`
          : t("clikoda.question_flagged");
        setMessages((m) => [...m, { role: "system", text }]);
        // Une question fausse ne garde ni le verrou ni l'encadré en jeu.
        if (gatedRef.current) setGatedState(false);
        if (liveQaIdRef.current !== null) closeQa();
      }
    };
    // Présence : fenêtre masquée ou application passée au second plan. C'est le
    // seul signal d'absence dont dispose la dérive passive d'attention côté
    // serveur — sans lui, `attention` ne mesurait que la performance aux questions.
    let away = false;
    const reportPresence = () => {
      // En pause, l'élève est parti : on ne l'observe plus (le serveur l'ignore aussi).
      if (pausedRef.current) return;
      const hidden = document.hidden || !document.hasFocus();
      if (hidden === away || ws.readyState !== WebSocket.OPEN) return;
      away = hidden;
      ws.send(JSON.stringify({ type: "activity", hidden }));
    };
    document.addEventListener("visibilitychange", reportPresence);
    window.addEventListener("blur", reportPresence);
    window.addEventListener("focus", reportPresence);
    // Engagement : défilement, souris, clavier. Rester longtemps sur une page
    // en la parcourant (deuxième colonne, retour sur un schéma) n'est pas du
    // décrochage ; sans ce signal, la dérive passive le comptait comme tel.
    // Compressé : au plus un message toutes les ENGAGED_REPORT_MS.
    let lastEngaged = 0;
    const reportEngaged = () => {
      if (pausedRef.current) return;
      const now = Date.now();
      if (now - lastEngaged < ENGAGED_REPORT_MS || ws.readyState !== WebSocket.OPEN) return;
      lastEngaged = now;
      ws.send(JSON.stringify({ type: "activity", hidden: false, engaged: true }));
    };
    const engagedEvents: (keyof WindowEventMap)[] = ["wheel", "scroll", "mousemove", "keydown", "pointerdown", "touchmove"];
    for (const ev of engagedEvents) window.addEventListener(ev, reportEngaged, { capture: true, passive: true });
    // Lecture active : un surlignage, une note enregistrés (le carnet). Le
    // serveur en crédite l'attention, à sa cadence.
    const offEngagement = onEngagement((action) => {
      if (pausedRef.current || ws.readyState !== WebSocket.OPEN) return;
      ws.send(JSON.stringify({ type: "engage", action }));
    });

    wsRef.current = ws;
    return () => {
      document.removeEventListener("visibilitychange", reportPresence);
      window.removeEventListener("blur", reportPresence);
      window.removeEventListener("focus", reportPresence);
      for (const ev of engagedEvents) window.removeEventListener(ev, reportEngaged, { capture: true });
      offEngagement();
      ws.close();
    };
  }, [docId, demo, ended]);

  // Le mode a changé (badge du lecteur, bibliothèque) : le serveur relit le
  // réglage et le note au journal de la séance.
  const lastModeKey = useRef(readingMode.key);
  useEffect(() => {
    if (!readingMode.key) return;
    if (lastModeKey.current && lastModeKey.current !== readingMode.key) {
      const ws = wsRef.current;
      if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "reading_mode" }));
    }
    lastModeKey.current = readingMode.key;
  }, [readingMode.key]);

  // La page à l'écran, dès que le socket est ouvert (`connected`) : ouvert sur
  // le marque-page, le lecteur n'est pas en page 1 quand le socket s'ouvre, et
  // le serveur doit le savoir avant l'entrée en lecture.
  useEffect(() => {
    const ws = wsRef.current;
    if (pausedRef.current) return;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "viewport", page: currentPage, session_id: sessionId ?? null }));
  }, [currentPage, sessionId, connected]);

  // Pause de la lecture : un message à l'arrêt, un à la reprise. Le serveur
  // mesure la durée et ce qui l'a précédée (services/pause.py) ; ici on ne fait
  // que signaler. Socket fermé (séance terminée pendant la pause) : rien ne
  // part, le serveur enregistre la pause à la déconnexion.
  const pauseSentRef = useRef(false);
  useEffect(() => {
    const ws = wsRef.current;
    const live = !demo && ws !== null && ws.readyState === WebSocket.OPEN;
    if (paused && !pauseSentRef.current) {
      pauseSentRef.current = true;
      if (live) ws.send(JSON.stringify({ type: "pause", source: paused.source, minutes: paused.plannedMin }));
    } else if (!paused && pauseSentRef.current) {
      pauseSentRef.current = false;
      if (live) ws.send(JSON.stringify({ type: "resume" }));
      setMessages((m) => [...m, { role: "system", text: t("clikoda.pause_over") }]);
    }
  }, [paused, demo, t]);

  // Entrée dans la lecture : le serveur démarre le warm-up de la première
  // question, et juge le rythme de la révision éclair. `connected` couvre le
  // socket pas encore ouvert à la sortie du sas ; un envoi répété est sans
  // effet côté serveur (la révision n'est enregistrée qu'une fois par séance).
  // La page à l'écran part avec : la lecture y est comptée dès le départ.
  useEffect(() => {
    const ws = wsRef.current;
    if (reading && connected && ws && ws.readyState === WebSocket.OPEN) {
      ws.send(
        JSON.stringify({
          type: "start_reading",
          session_id: sessionIdRef.current ?? null,
          page: pageRef.current,
          warmup: warmupRef.current,
        }),
      );
    }
  }, [reading, connected]);

  // ── La séance de démonstration ──────────────────────────────────────────
  //
  // Les répliques ne se déroulent pas toutes seules : la visite les déclenche,
  // une par étape, pour que la bulle qui les explique soit déjà à l'écran quand
  // elles arrivent. Rien ici ne part sur le réseau.
  const playDemo = useCallback(
    (beat: DemoBeat) => {
      if (beat === "question") {
        openQa({
          question: t(DEMO_QUESTION.questionKey),
          choices: DEMO_QUESTION.choiceKeys.map((key) => t(key)),
          type: DEMO_QUESTION.type,
          mask: null,
          page: pageRef.current,
        });
        setOpen(true);
        return;
      }
      const { userKey, assistantKey } = DEMO_BEATS[beat];
      setOpen(true);
      if (userKey) setMessages((m) => [...m, { role: "user", text: t(userKey) }]);
      if (!assistantKey) return;
      // Un temps de réflexion simulé : sans lui, la réponse apparaît d'un bloc
      // en même temps que la question, et on ne comprend pas qui dit quoi.
      setBusy(true);
      window.setTimeout(() => {
        setBusy(false);
        setMessages((m) => [...m, { role: "assistant", text: t(assistantKey) }]);
        // Les surlignages, eux, sont VRAIS : ils passent par la recherche PDFium
        // du lecteur. S'ils ne trouvent pas leur phrase dans le PDF, il ne se
        // passe rien de visible et la visite continue.
        onHighlightsRef.current?.(
          [
            { quote: DEMO_QUOTES.key, purpose: "key" },
            { quote: DEMO_QUOTES.explain, purpose: "explain" },
          ],
          pageRef.current,
        );
      }, DEMO_THINKING_MS);
    },
    [t],
  );

  // Intensif (lot G) : l'unité dont la question est en jeu — « Réessayer » la
  // redemande — et le relais de l'avancement vers le lecteur.
  const intensiveUnitRef = useRef<{ page: number; rank: number } | null>(null);
  const onIntensiveProgressRef = useRef(onIntensiveProgress);
  useEffect(() => {
    onIntensiveProgressRef.current = onIntensiveProgress;
  }, [onIntensiveProgress]);
  /** La question de l'unité est arrivée, ou n'arrivera pas : le lecteur rend son bouton. */
  function settleIntensive() {
    const unit = intensiveUnitRef.current;
    if (unit) onIntensiveProgressRef.current?.({ page: unit.page, rank: unit.rank });
  }
  function askIntensive(page: number, rank: number) {
    intensiveUnitRef.current = { page, rank };
    setOpen(true);
    setBusy(true);
    sendRaw({ type: "intensive_question", page, rank, session_id: sessionId ?? null });
  }
  useEffect(() => {
    if (demo) return;
    onIntensiveReady?.({ ask: askIntensive, stuck: () => sendRaw({ type: "intensive_stuck" }) });
    return () => onIntensiveReady?.(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demo, sessionId]);

  // La visite ne peut piloter le panneau que tant qu'il est monté.
  useEffect(() => {
    if (!demo) return;
    onDemoReady?.({ openPanel: () => setOpen(true), play: playDemo });
    return () => onDemoReady?.(null);
    // `onDemoReady` est stable (useCallback côté Reader) ; le relire à chaque
    // rendu rebrancherait les contrôles en boucle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demo, playDemo]);

  useEffect(() => {
    bodyRef.current?.scrollTo({ top: bodyRef.current.scrollHeight, behavior: "smooth" });
  }, [messages, busy]);

  // Mesure la zone parente (conteneur du lecteur = parent du wrapper react-rnd,
  // celui que `bounds="parent"` contraint) pour ancrer la disposition « à droite ».
  useLayoutEffect(() => {
    const measure = () => {
      const container = panelRef.current?.parentElement?.parentElement as HTMLElement | null;
      if (container && container.clientHeight > 0) setParentSize({ w: container.clientWidth, h: container.clientHeight });
      else setParentSize({ w: window.innerWidth, h: window.innerHeight });
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [open, layout]);

  useEffect(() => {
    if (!demo) save(LS_LAYOUT, layout);
  }, [layout, demo]);

  const onDockChangeRef = useRef(onDockChange);
  onDockChangeRef.current = onDockChange;
  const docked = open && layout === "dockRight" ? dockWidth : 0;
  useEffect(() => {
    onDockChangeRef.current?.(docked);
  }, [docked]);
  useEffect(() => () => onDockChangeRef.current?.(0), []);

  // Géométrie courante du panneau selon la disposition choisie.
  const dockRect: Rect = { x: Math.max(0, parentSize.w - dockWidth), y: DOCK_TOP, width: dockWidth, height: Math.max(240, parentSize.h - DOCK_TOP - 12) };
  const rect: Rect = layout === "dockRight" ? dockRect : floatRect;

  function applyFloatRect(next: Rect) {
    setFloatRect(next);
    save(LS_RECT, next);
  }
  function applyDockWidth(w: number) {
    const clamped = Math.max(300, Math.min(720, Math.round(w)));
    setDockWidth(clamped);
    save(LS_DOCKW, clamped);
  }

  function sendRaw(payload: object): boolean {
    // Séance de démonstration : rien ne part. Les commandes restent cliquables
    // — c'est la moitié de ce que la visite montre — mais elles n'atteignent
    // aucun serveur, et surtout pas « Clikoda est indisponible », qui serait faux
    // et alarmant au premier lancement.
    if (demo) return false;
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      setMessages((m) => [...m, { role: "assistant", text: t("clikoda.unavailable") }]);
      return false;
    }
    ws.send(JSON.stringify(payload));
    return true;
  }

  /** Une demande part : l'attente annoncée pour la précédente ne la suit pas
   *  (elle n'est affichée que pendant `busy`, et repart de rien ici). */
  function beginRequest() {
    setWait(null);
    setBusy(true);
  }

  /** Les extraits joints au contexte, tels qu'ils partent avec une demande. */
  function attachedContext() {
    return (contextChipsRef.current ?? []).map(({ page, text: snippet }) => ({ page, text: snippet }));
  }

  function ask() {
    const text = draft.trim();
    if (!text || busy) return;
    // Les extraits joints suivent LA question qu'ils accompagnent : ils
    // s'affichent dans sa bulle, et la suivante part sans eux. Ils restaient
    // sinon sous le champ et repartaient avec chaque question.
    const context = attachedContext();
    setMessages((m) => [...m, { role: "user", text, ...(context.length ? { context } : {}) }]);
    setDraft("");
    beginRequest();
    // Message non parti : on rend la main. Sans ça, l'indicateur « Clikoda
    // réfléchit… » tournait indéfiniment sur une connexion fermée. Les
    // extraits, eux, restent sous le champ pour un nouvel essai.
    if (!sendRaw({ type: "ask", question: text, page: pageRef.current, selected_snippets: context.map((c) => c.text) })) {
      setBusy(false);
      return;
    }
    if (context.length) onContextConsumed?.();
  }

  /** Reformuler, résumer, curiosité : sur les extraits joints quand il y en
   *  a (ils partent avec la commande, comme avec une question), sur la page sinon. */
  function action(type: "rephrase" | "recap" | "hook", label: string) {
    if (busy) return;
    const context = attachedContext();
    setMessages((m) => [...m, { role: "user", text: label, ...(context.length ? { context } : {}) }]);
    beginRequest();
    if (!sendRaw({ type, page: pageRef.current, selected_snippets: context.map((c) => c.text) })) {
      setBusy(false);
      return;
    }
    if (context.length) onContextConsumed?.();
  }

  /** « Annuler » : la main est rendue tout de suite, et le serveur coupe la
   *  génération en vol par le même chemin que la fermeture du lecteur
   *  (`POST /api/reader/cancel`). Sur une machine lente, la file peut tenir
   *  la réponse d'annulation plusieurs minutes : on ne l'attend pas. */
  function cancelRequest() {
    cancelledRef.current = true;
    setBusy(false);
    setMessages((m) => [...m, { role: "system", text: t("clikoda.cancelled") }]);
    restoreGate();
    api.cancelGenerations().catch(() => {});
  }

  function changeMode(m: (typeof MODES)[number]) {
    setMode(m);
    sendRaw({ type: "mode", mode: m });
    // Mémorisé pour les séances suivantes (lot D).
    if (!demo) api.setPreferences({ assistant_submode: m }).catch(() => {});
  }

  function startQa() {
    if (busy) return;
    // Séance de démonstration : « Quiz-moi » rejoue la question écrite d'avance
    // plutôt que d'en demander une. C'est ce que la visite annonce — on montre
    // le geste, on ne fait pas tourner l'évaluateur.
    if (demo) {
      playDemo("question");
      return;
    }
    // Intensif : « Réessayer » redemande la question de l'unité en cours.
    const unit = intensiveUnitRef.current;
    if (unit) {
      askIntensive(unit.page, unit.rank);
      return;
    }
    // « Nouvelle question » / « Réessayer » : la carte reste en jeu (boutons
    // désactivés par `busy`) jusqu'à l'arrivée de la suivante, qui la remplace
    // et la laisse dans le fil en lecture seule (`openQa`). La clore ici
    // désarmait le verrou côté client si la génération échouait ou était
    // annulée (`restoreGate` ne trouvait plus de carte), alors que le serveur
    // restait verrouillé : Clikoda se taisait pour toute la séance.
    // Extraits joints : la question porte sur eux. Tous pris sur une même
    // page, c'est elle qui fait page-contexte (zone cadrée, passage caché).
    const context = attachedContext();
    const pages = new Set(context.map((c) => c.page));
    const page = pages.size === 1 ? context[0].page : pageRef.current;
    beginRequest();
    if (!sendRaw({ type: "start_qa", page, session_id: sessionId ?? null, selected_snippets: context.map((c) => c.text) })) {
      setBusy(false);
      restoreGate();
      return;
    }
    if (context.length) onContextConsumed?.();
    // Même après une réponse fausse : le temps que Clikoda prépare la question
    // suivante, on est libre de bouger dans le document.
    releaseWhileThinking();
  }

  /** La carte de Clikoda est acceptée : le lecteur ouvre SON écran de pause, le
   *  même que celui du bouton — une seule pause, un seul chemin vers le serveur. */
  function acceptPause() {
    if (!pause) return;
    onPauseRequest?.(pause.minutes);
    setPause(null);
  }

  function submitQa(answer: string) {
    const qa = liveQa();
    if (busy || !answer.trim() || !qa) return;
    // C'est la réponse envoyée qui reste dans l'encadré, pas le brouillon
    // (vide pour un QCM ou une remise en ordre).
    patchQa(qa.id, { answer });
    if (demo) {
      // Verdict écrit d'avance : aucune réponse n'est évaluée, donc rien n'est
      // enregistré ni compté dans la rétention du profil.
      patchQa(qa.id, { feedback: { verdict: DEMO_QUESTION.verdict, feedback: t(DEMO_QUESTION.feedbackKey) } });
      return;
    }
    beginRequest();
    if (!sendRaw({ type: "qa_answer", question: qa.question, answer, page: pageRef.current, session_id: sessionId ?? null })) {
      setBusy(false);
      return;
    }
    // Le temps que Clikoda corrige, le lecteur est rendu. Le verrou, lui, reste
    // armé — si la réponse est fausse, le lecteur revient se caler sur la zone.
    releaseWhileThinking();
  }

  /** La question de l'élève qui a amené la réponse n° `index`, s'il y en a une. */
  function previousQuestion(index: number): string {
    for (let i = index - 1; i >= 0; i--) {
      if (messages[i].role === "user") return messages[i].text;
    }
    return "";
  }

  async function makeFlashcard(index: number) {
    // Un seul départ par réponse : le second clic — pendant la création ou
    // après — ne fait rien. Le serveur reconnaît de toute façon l'échange déjà
    // transformé, mais l'appel LLM serait parti pour rien.
    if (flashcardState[index]) return;
    setFlashcardState((s) => ({ ...s, [index]: "pending" }));
    let front = t("clikoda.note_front");
    for (let i = index - 1; i >= 0; i--) {
      if (messages[i].role === "user") {
        front = messages[i].text;
        break;
      }
    }
    try {
      // Flashcard intelligente : le LLM réécrit recto/verso en carte autoportante.
      const { created } = await api.createFlashcardFromExchange(front, messages[index].text, docId, pageRef.current);
      setFlashcardState((s) => ({ ...s, [index]: "done" }));
      setMessages((m) => [...m, { role: "system", text: t(created ? "clikoda.fc_created" : "clikoda.fc_exists") }]);
    } catch {
      setFlashcardState((s) => {
        const next = { ...s };
        delete next[index];
        return next;
      });
      setMessages((m) => [...m, { role: "system", text: t("clikoda.fc_failed") }]);
    }
  }

  if (!open) {
    return <ClikodaBubble scanning={scanning} onOpen={() => setOpen(true)} title={t("clikoda.open")} fixed={demo} />;
  }

  // Vert : le socket est ouvert ET Clikoda a un modèle. Ambre : elle est là mais
  // ne peut pas répondre (la raison vient du serveur, traduite ici). Gris : pas
  // de socket. Tant que l'état n'est pas connu, on ne crie pas au loup.
  const clikodaState = !connected
    ? { tone: "bg-muted-light", label: t("clikoda.disconnected") }
    : llmOk
      ? { tone: "bg-success", label: t("clikoda.connected") }
      : {
          tone: "bg-warning",
          label: t("clikoda.offline_reason", {
            reason: t(`settings.clikoda.reason_${llm?.reason ?? "ollama_down"}`, {
              model: llm?.requested_missing ?? llm?.model ?? "",
            }),
          }),
        };

  return (
    <Rnd
      size={{ width: rect.width, height: rect.height }}
      position={{ x: rect.x, y: rect.y }}
      minWidth={300}
      minHeight={layout === "dockRight" ? 240 : 320}
      bounds="parent"
      // Rien ne bouge pendant la visite : ni déplacement, ni redimensionnement.
      enableResizing={!demo}
      disableDragging={demo || layout === "dockRight"}
      dragHandleClassName="clikoda-drag"
      // Les contrôles vivent DANS la poignée de déplacement : sans ce `cancel`, cliquer
      // le sélecteur de mode arme un déplacement, et la liste native avale le mouseup
      // qui devait le terminer -> le panneau reste collé à la souris.
      cancel=".clikoda-nodrag"
      onDragStop={(_e, d) => {
        if (layout === "float") applyFloatRect({ ...floatRect, x: d.x, y: d.y });
      }}
      onResizeStop={(_e, _dir, refEl, _delta, position) => {
        const w = parseFloat(refEl.style.width);
        const h = parseFloat(refEl.style.height);
        if (layout === "dockRight") applyDockWidth(w);
        else applyFloatRect({ x: position.x, y: position.y, width: w, height: h });
      }}
      style={{ zIndex: 50 }}
    >
      <div ref={panelRef} style={panelStyle}>
        <div className="clikoda-drag" style={{ ...headerStyle, cursor: layout === "dockRight" ? "default" : "move" }}>
          <strong className="flex items-center gap-1.5 text-sm text-accent-foreground">
            <ClikodaHead className="h-3.5 w-auto shrink-0" style={{ color: "var(--accent-ink)" }} />
            Clikoda
            {/* Le voyant était 🟢/⚪️ : deux emoji dont le rendu change d'un OS à
                l'autre, et dont personne ne devine le sens. Une pastille + une
                infobulle disent la même chose, en toutes lettres au survol.
                TROIS états, parce que « connecté » ne voulait pas dire
                « Clikoda répond » : le socket du lecteur peut être ouvert et le
                modèle absent — c'est même le cas le plus fréquent d'une
                installation neuve. Ambre dit « je suis là, mais je n'ai pas de
                modèle », et l'infobulle donne la raison. */}
            <Tooltip>
              <TooltipTrigger asChild>
                <span
                  role="status"
                  aria-label={clikodaState.label}
                  className={cn(
                    "size-2 rounded-full transition-colors duration-normal ease-brand",
                    clikodaState.tone,
                  )}
                />
              </TooltipTrigger>
              <TooltipContent>{clikodaState.label}</TooltipContent>
            </Tooltip>
          </strong>
          <div className="clikoda-nodrag" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            {/* Le <select> natif affichait « discret / normal / coach » bruts, non
                traduits, et non stylables. Chaque mode explique maintenant ce
                qu'il change — mais seulement pendant le choix : `SelectValue`
                recopierait sinon l'explication dans le bouton fermé, qui
                mangeait la moitié de l'en-tête. Ses enfants explicites
                réduisent le bouton au seul nom du mode. */}
            {submodes.length > 0 && (
            <Select value={mode} onValueChange={(v) => changeMode(v as (typeof MODES)[number])}>
              <SelectTrigger
                size="sm"
                data-tour="clikoda-mode"
                aria-label={t("clikoda.mode_label")}
                className="h-7 w-auto gap-1 border-border bg-surface text-[11px]"
              >
                <SelectValue>{t(`clikoda.mode_${mode}`)}</SelectValue>
              </SelectTrigger>
              <SelectContent>
                {submodes.map((m) => (
                  <SelectItem key={m} value={m} className="text-xs">
                    <span className="flex flex-col">
                      <span className="font-semibold">{t(`clikoda.mode_${m}`)}</span>
                      <span className="text-[11px] text-muted-foreground">
                        {t(`clikoda.mode_${m}_hint`)}
                      </span>
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            )}
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t("clikoda.focus")}
                  onClick={() => sendRaw({ type: "focus" })}
                >
                  <Target className="size-4" aria-hidden />
                </Button>
              </TooltipTrigger>
              <TooltipContent>{t("clikoda.focus")}</TooltipContent>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={layout === "dockRight" ? t("clikoda.float") : t("clikoda.dock_right")}
                  onClick={() => setLayout(layout === "dockRight" ? "float" : "dockRight")}
                  className={layout === "dockRight" ? "text-brand-ink" : undefined}
                >
                  {layout === "dockRight" ? (
                    <Maximize2 className="size-4" aria-hidden />
                  ) : (
                    <PanelRight className="size-4" aria-hidden />
                  )}
                </Button>
              </TooltipTrigger>
              <TooltipContent>
                {layout === "dockRight" ? t("clikoda.float") : t("clikoda.dock_right")}
              </TooltipContent>
            </Tooltip>
            {!gated && (
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={t("common.close")}
                onClick={() => setOpen(false)}
              >
                <X className="size-4" aria-hidden />
              </Button>
            )}
          </div>
        </div>

        {/* Le fil de conversation : trois étapes de la visite s'y ancrent (la
            découverte du panneau, la réponse à une question, l'intervention
            autonome). Une seule ancre pour les trois — c'est bien le même
            endroit qu'on désigne à chaque fois. */}
        <div ref={bodyRef} data-tour="clikoda-body" data-testid="clikoda-body" style={bodyStyle}>
          {messages.map((m, i) =>
            m.role === "system" ? (
              <div key={i} style={{ alignSelf: "center", fontSize: 11, color: "var(--muted)", fontStyle: "italic" }}>
                {m.text}
              </div>
            ) : m.role === "qa" && m.qa ? (
              // L'encadré en jeu porte l'ancre de la visite ; les autres sont
              // des traces, à leur place dans le fil.
              <div key={`qa-${m.qa.id}`} data-tour={m.qa.id === liveQaId ? "clikoda-qa" : undefined} style={{ alignSelf: "stretch" }}>
                <QaCard
                  record={m.qa}
                  live={m.qa.id === liveQaId}
                  draft={qaDraft}
                  setDraft={setQaDraft}
                  busy={busy}
                  locked={gated}
                  onSubmit={submitQa}
                  onNext={startQa}
                  onClose={closeQa}
                  canFlag={m.qa.id === flaggableQaId && !m.qa.flagged}
                  onFlag={flagQa}
                />
              </div>
            ) : (
              <div key={i} data-role={m.role} style={{ alignSelf: m.role === "user" ? "flex-end" : "flex-start", maxWidth: "88%" }}>
                {m.context?.length ? (
                  <div
                    role="group"
                    aria-label={t("clikoda.context_attached")}
                    data-testid="message-context"
                    style={{ display: "flex", flexWrap: "wrap", justifyContent: "flex-end", gap: 4, marginBottom: 4 }}
                  >
                    {m.context.map((c, ci) => (
                      <span key={ci} style={contextChipStyle} title={c.text}>
                        <span style={{ maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {t("clikoda.context_chip", { n: c.page })} · {c.text}
                        </span>
                      </span>
                    ))}
                  </div>
                ) : null}
                <div
                  style={bubble(m.role === "user" ? "user" : "assistant")}
                  onClick={m.role === "assistant" ? handlePageRefClick : undefined}
                  dangerouslySetInnerHTML={{
                    __html: renderMathToHtml(
                      m.text,
                      m.role === "assistant" ? { pageLinks: true, maxPage: pageCount } : undefined,
                    ),
                  }}
                />
                {m.role === "assistant" && i > 0 && (
                  <button
                    onClick={() => makeFlashcard(i)}
                    disabled={Boolean(flashcardState[i])}
                    aria-disabled={Boolean(flashcardState[i])}
                    title={t("clikoda.flashcard_hint")}
                    className="mt-1 rounded-[4px] border-none bg-transparent p-0 text-[11px] text-brand-ink
                               underline-offset-2 transition-colors duration-fast ease-brand
                               hover:text-accent-foreground hover:underline
                               disabled:cursor-default disabled:text-muted-foreground disabled:no-underline
                               focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
                  >
                    {flashcardState[i] === "pending"
                      ? t("clikoda.fc_pending")
                      : flashcardState[i] === "done"
                        ? t("clikoda.fc_done")
                        : t("clikoda.flashcard")}
                  </button>
                )}
                {m.role === "assistant" && i > 0 && !demo && (
                  // Partager l'échange (D6) : la question qui l'a amené, et la réponse.
                  <span className="ml-3">
                    <ShareDialog kind="exchange" payload={{ question: previousQuestion(i), answer: m.text }} />
                  </span>
                )}
              </div>
            ),
          )}
          {pause && <PauseCard pause={pause} onStart={acceptPause} onDismiss={() => setPause(null)} />}
          {busy && (
            <div className="flex flex-col gap-1.5 self-start">
              <div role="status" aria-live="polite" className="flex items-center gap-2 text-xs text-muted-foreground">
                {/* Le texte italique « Clikoda réfléchit… » était immobile : rien ne
                    distinguait une attente en cours d'une interface figée. Le
                    contour de sa tête se trace, et ses trois clics partent devant
                    elle — un coda, le signal d'un cachalot. */}
                <ClikodaHead outline coda className="h-6 w-auto shrink-0" style={{ color: "var(--accent-ink)" }} />
                {t("clikoda.thinking")}
              </div>
              {/* Machine lente ou mode économe : l'attente se chiffre en minutes.
                  On la dit, et on laisse partir — la minute affichée est une
                  conversion d'unité, pas un budget. */}
              {wait !== null && (
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span>{t("clikoda.wait", { minutes: Math.max(1, Math.ceil(wait / 60)) })}</span>
                  <Button variant="chip" size="sm" onClick={cancelRequest}>
                    {t("clikoda.cancel")}
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>

        <div data-tour="clikoda-chips" style={{ display: "flex", gap: 6, padding: "6px 10px", flexWrap: "wrap", borderTop: "1px solid var(--border)" }}>
          <Button variant="chip" size="sm" disabled={busy} onClick={() => action("rephrase", t("clikoda.rephrase_cmd"))}>
            {t("clikoda.rephrase")}
          </Button>
          <Button variant="chip" size="sm" disabled={busy} onClick={() => action("recap", t("clikoda.recap_cmd"))}>
            {t("clikoda.recap")}
          </Button>
          <Button variant="chip" size="sm" disabled={busy} onClick={() => action("hook", t("clikoda.curiosity_cmd"))}>
            {t("clikoda.curiosity")}
          </Button>
          {modeFlags.questions && (
            <Button
              variant="chip"
              size="sm"
              disabled={busy}
              onClick={startQa}
              className="border-brand text-accent-foreground"
            >
              {t("clikoda.quizme")}
            </Button>
          )}
        </div>

        {contextChips && contextChips.length > 0 && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, padding: "6px 10px", borderTop: "1px solid var(--border)" }}>
            {contextChips.map((c) => (
              <span key={c.id} style={contextChipStyle} title={c.text}>
                <span style={{ maxWidth: 160, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {t("clikoda.context_chip", { n: c.page })} · {c.text}
                </span>
                <button onClick={() => onRemoveContextChip?.(c.id)} style={chipClose} title={t("clikoda.context_remove")}>
                  ✕
                </button>
              </span>
            ))}
          </div>
        )}

        <div style={{ display: "flex", alignItems: "flex-end", gap: 8, padding: 10, borderTop: "1px solid var(--border)" }}>
          <AutoGrowTextarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onSubmit={ask}
            placeholder={t("clikoda.placeholder", { n: currentPage })}
            style={inputStyle}
          />
          <Button
            onClick={ask}
            pending={busy}
            aria-label={t("clikoda.send")}
            size="icon"
            className="shrink-0"
          >
            {!busy && <CornerDownLeft className="size-4" aria-hidden />}
          </Button>
        </div>
      </div>
    </Rnd>
  );
}

// Fond translucide : on voit le PDF à travers la zone de discussion.
const panelStyle: React.CSSProperties = {
  display: "flex", flexDirection: "column", height: "100%",
  background: "color-mix(in srgb, var(--surface) 62%, transparent)",
  backdropFilter: "blur(12px) saturate(1.1)", WebkitBackdropFilter: "blur(12px) saturate(1.1)",
  border: "1px solid var(--border)", borderRadius: "var(--radius-md)", boxShadow: "var(--shadow-lg)", overflow: "hidden",
};
const headerStyle: React.CSSProperties = {
  display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 12px",
  background: "color-mix(in srgb, var(--accent-soft) 75%, transparent)", cursor: "move", userSelect: "none",
};
const bodyStyle: React.CSSProperties = { flex: 1, overflow: "auto", padding: 12, display: "flex", flexDirection: "column", gap: 8 };
// Champ de saisie : passé à AutoGrowTextarea, qui attend un objet de style.
const inputStyle: React.CSSProperties = {
  flex: 1, border: "1px solid var(--border)", borderRadius: "var(--radius-sm)", padding: "8px 10px",
  background: "var(--bg)", color: "var(--text)", fontSize: 13,
};
const chip: React.CSSProperties = {
  border: "1px solid var(--border)", background: "var(--surface-soft)", color: "var(--text-soft)",
  borderRadius: 999, padding: "4px 10px", fontSize: 12, cursor: "pointer",
};
// L'encadré de question. En jeu : bord à l'accent, fond de surface. Joué :
// le même encadré, en plus discret (bord gauche seulement, fond adouci), pour
// qu'on distingue d'un coup d'œil ce qui est à jouer de ce qui a été joué.
const qaLiveStyle: React.CSSProperties = {
  display: "flex", flexDirection: "column", gap: 8, padding: 12,
  border: "1px solid var(--accent)", borderRadius: "var(--radius-md)", background: "var(--surface)",
};
const qaRecordStyle: React.CSSProperties = {
  display: "flex", flexDirection: "column", gap: 8, padding: "10px 12px",
  borderLeft: "3px solid var(--accent)", borderRadius: "var(--radius-md)", background: "var(--surface-soft)",
};
const pauseCardStyle: React.CSSProperties = {
  alignSelf: "stretch", display: "flex", flexDirection: "column", gap: 8, padding: 12,
  border: "1px solid var(--accent)", borderRadius: "var(--radius-md)", background: "var(--accent-soft)",
};
const contextChipStyle: React.CSSProperties = {
  display: "inline-flex", alignItems: "center", gap: 6, maxWidth: "100%",
  background: "var(--accent-soft)", color: "var(--accent-ink)", border: "1px solid var(--border)",
  borderRadius: 999, padding: "3px 8px", fontSize: 11,
};
const chipClose: React.CSSProperties = {
  border: "none", background: "transparent", color: "var(--accent-ink)", cursor: "pointer", fontSize: 11, padding: 0, lineHeight: 1,
};

// ── Bulle Clikoda : le cachalot du logo, à l'accent, sans fond, déplaçable. ───────
// Tournée vers le PDF (le lecteur est à gauche de la bulle, rangée par défaut à
// droite). Au repos, elle flotte et cligne de l'œil. Pendant qu'elle inspecte la
// page (`scanning`), elle y lance ses clics — l'écholocation du cachalot — sans
// cligner.
function ClikodaBubble({
  scanning,
  onOpen,
  title,
  fixed = false,
}: {
  scanning: boolean;
  onOpen: () => void;
  title: string;
  /** Visite guidée : toujours le même coin, et pas déplaçable. */
  fixed?: boolean;
}) {
  // La silhouette seule (164 × 94) : la boîte suit ses proportions, plus de
  // quoi flotter.
  const WIDTH = 68;
  const HEIGHT = 44;
  const movedRef = useRef(false);

  const start: Rect = { ...loadRect(LS_BUBBLE, { x: 0, y: 0, width: WIDTH, height: HEIGHT }) };
  const corner = { x: Math.max(12, window.innerWidth - WIDTH - 26), y: Math.max(12, window.innerHeight - HEIGHT - 26) };
  // La position mémorisée est ignorée pendant la visite : l'étape qui présente
  // la bulle doit la trouver au même endroit chez tout le monde.
  const defaultPos = fixed || !(start.x || start.y) ? corner : { x: start.x, y: start.y };

  return (
    <Rnd
      default={{ x: defaultPos.x, y: defaultPos.y, width: WIDTH, height: HEIGHT }}
      enableResizing={false}
      disableDragging={fixed}
      bounds="parent"
      onDragStart={() => { movedRef.current = false; }}
      onDrag={() => { movedRef.current = true; }}
      onDragStop={(_e, d) => save(LS_BUBBLE, { x: d.x, y: d.y, width: WIDTH, height: HEIGHT })}
      style={{ zIndex: 50 }}
    >
      <div data-tour="clikoda" className="clikoda-float" style={{ width: WIDTH, height: HEIGHT }}>
        {/* C'était un <div onClick> : la seule façon d'ouvrir Clikoda était un clic
            souris — pas de tabulation, pas d'Entrée, rien d'annoncé. Un vrai
            <button> rend l'assistant atteignable au clavier, et `movedRef`
            continue de distinguer un clic d'une fin de glissement. */}
        <button
          type="button"
          title={title}
          aria-label={title}
          data-scanning={scanning || undefined}
          onClick={() => { if (!movedRef.current) onOpen(); }}
          className="rounded-md border-none bg-transparent p-0 focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
          style={bubbleStyle}
        >
          {/* L'œil est peint (et non percé) : c'est lui qui se ferme. Percé, il
              laisserait voir la page — et ne pourrait pas cligner. Le miroir
              porte aussi les clics, qui partent donc vers le PDF. */}
          <ClikodaHead
            eye="var(--on-accent)"
            blink={!scanning}
            coda={scanning}
            codaOverflow
            style={{
              width: WIDTH,
              color: "var(--accent)",
              transform: "scaleX(-1)",
              // Sans fond, c'est l'ombre qui la détache de la page.
              filter: "drop-shadow(0 6px 8px rgba(11, 18, 32, 0.28))",
            }}
          />
        </button>
      </div>
    </Rnd>
  );
}

const bubbleStyle: React.CSSProperties = {
  width: "100%", height: "100%", cursor: "pointer", display: "grid", placeItems: "center",
};

/** Pause recommandée : une carte qu'on peut PRENDRE.
 *
 *  `suggest_pause` existait de bout en bout côté serveur et se rendait comme
 *  une phrase de plus dans le fil : rien ne la distinguait, rien ne la
 *  déclenchait. La prendre ouvre l'écran de pause du lecteur, qui tient le
 *  décompte de la durée conseillée (features/session/PauseSas.tsx). */
function PauseCard({
  pause,
  onStart,
  onDismiss,
}: {
  pause: Pause;
  onStart: () => void;
  onDismiss: () => void;
}) {
  const t = useT();
  return (
    <div style={pauseCardStyle} role="group" aria-label={t("clikoda.pause_title")}>
      <div
        className="flex items-center gap-1.5 text-[11px] font-bold tracking-wide uppercase"
        style={{ color: "var(--accent-ink)" }}
      >
        <Coffee className="size-3.5" aria-hidden />
        {t("clikoda.pause_title")}
      </div>

      {pause.message && <MathText text={pause.message} style={{ display: "block", fontSize: 13, color: "var(--text)" }} />}

      <div className="text-xs text-muted-foreground">{t("clikoda.pause_note")}</div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button onClick={onStart} style={{ ...chip, borderColor: "var(--accent)", color: "var(--accent-ink)" }}>
          {t("clikoda.pause_start", { n: pause.minutes })}
        </button>
        <button onClick={onDismiss} style={chip}>
          {t("clikoda.pause_decline")}
        </button>
      </div>
    </div>
  );
}

/**
 * L'encadré d'une question, en jeu ou joué — le même, pour qu'il ne bouge pas
 * de place ni d'aspect entre les deux : on répond dedans, on y lit la
 * correction, et il reste là, à sa place dans le fil, quand on continue.
 */
function QaCard({
  record,
  live,
  draft,
  setDraft,
  busy,
  locked = false,
  onSubmit,
  onNext,
  onClose,
  canFlag = false,
  onFlag,
}: {
  record: QaRecord;
  /** En jeu : champ de réponse, puis boutons de suite. Sinon lecture seule. */
  live: boolean;
  draft: string;
  setDraft: (v: string) => void;
  busy: boolean;
  locked?: boolean;
  onSubmit: (answer: string) => void;
  onNext: () => void;
  onClose: () => void;
  /** La dernière question corrigée : « Question incorrecte » peut la retirer. */
  canFlag?: boolean;
  onFlag?: () => void;
}) {
  const t = useT();
  const { feedback } = record;
  // Verrouillé + réponse fausse : seule issue = une nouvelle question (pas de sortie).
  const stayLocked = live && locked && feedback?.verdict === "incorrect";
  return (
    <div style={live ? qaLiveStyle : qaRecordStyle} data-testid="qa-card" data-live={live || undefined}>
      <div className="flex flex-wrap items-center gap-2">
        <span style={{ fontSize: 11, fontWeight: 700, color: "var(--accent-ink)", letterSpacing: 0.4 }}>{t("flash.q")}</span>
        <QuestionTypeBadge type={record.type} />
      </div>
      <QuestionStem
        question={record.question}
        type={record.type}
        masked={live && !feedback && Boolean(record.mask)}
        showHint={live && !feedback}
      />

      {/* Conseil de régulation de séance (`session_hint`) : renseigné par le
          modèle quand l'attention passe sous son seuil, et rempli aussi par le
          repli hors ligne. Vide la plupart du temps. */}
      {live && record.hint && (
        <div className="flex items-start gap-1.5 text-xs text-muted-foreground">
          <Coffee className="mt-px size-3.5 shrink-0 text-brand-ink" aria-hidden />
          <span>
            <span className="sr-only">{t("clikoda.hint_label")} : </span>
            <MathText text={record.hint} />
          </span>
        </div>
      )}

      {live && !feedback && (
        <AnswerInput
          // Une nouvelle question doit repartir d'un widget vierge (étapes
          // remélangées, ordre remis à zéro) : la question sert de clé.
          key={record.id}
          type={record.type}
          choices={record.choices}
          seed={record.question}
          draft={draft}
          setDraft={setDraft}
          busy={busy}
          onSubmit={onSubmit}
        />
      )}

      {record.answer && (feedback || !live) && (
        <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
          <span style={{ fontSize: 11, color: "var(--muted)" }}>{t("clikoda.answer_given")}</span>
          <div
            style={{ ...bubble("user"), alignSelf: "flex-start", maxWidth: "100%" }}
            dangerouslySetInnerHTML={{ __html: renderMathToHtml(record.answer) }}
          />
        </div>
      )}

      {feedback && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {feedback.noWrongAnswer ? <ReflectionBadge /> : <VerdictBadge verdict={feedback.verdict} />}
          {/* La correction cite les formules du passage ($\alpha$…) comme
              l'énoncé : même rendu KaTeX, sinon le LaTeX s'affiche brut. */}
          {feedback.feedback && (
            <div
              style={{ fontSize: 13, color: "var(--text-soft)" }}
              dangerouslySetInnerHTML={{ __html: renderMathToHtml(feedback.feedback) }}
            />
          )}
          {live && feedback.hint && feedback.verdict === "incorrect" && (
            <div className="flex items-start gap-1.5 text-xs text-muted-foreground">
              <Lightbulb className="mt-px size-3.5 shrink-0 text-warning" aria-hidden />
              <span dangerouslySetInnerHTML={{ __html: renderMathToHtml(feedback.hint) }} />
            </div>
          )}
          {live && (
            <div style={{ display: "flex", gap: 8 }}>
              <button onClick={onNext} disabled={busy} style={{ ...chip, borderColor: "var(--accent)", color: "var(--accent-ink)" }}>
                {stayLocked ? t("clikoda.retry_question") : t("clikoda.new_question")}
              </button>
              {!stayLocked && (
                <button onClick={onClose} disabled={busy} style={chip}>
                  {t("clikoda.finish")}
                </button>
              )}
            </div>
          )}
          {record.flagged ? (
            <span style={{ fontSize: 11, color: "var(--muted)" }}>{t("clikoda.question_removed_label")}</span>
          ) : (
            canFlag &&
            onFlag && (
              <button
                type="button"
                onClick={onFlag}
                title={t("clikoda.flag_question_title")}
                data-testid="qa-flag"
                style={{ alignSelf: "flex-start", background: "none", border: 0, padding: 0, fontSize: 11, color: "var(--muted)", textDecoration: "underline", cursor: "pointer" }}
              >
                {t("clikoda.flag_question")}
              </button>
            )
          )}
        </div>
      )}
    </div>
  );
}

function bubble(role: "user" | "assistant"): React.CSSProperties {
  return {
    padding: "8px 12px", borderRadius: 14, fontSize: 13, lineHeight: 1.45, whiteSpace: "pre-wrap",
    background: role === "user" ? "var(--accent-soft)" : "var(--surface-soft)",
    color: role === "user" ? "var(--accent-hover)" : "var(--text)", border: "1px solid var(--border)",
  };
}
