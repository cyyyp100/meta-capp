// features/library/DocumentCard.tsx — Une carte de la grille.
//
// Extraite de routes/Home.tsx, augmentée de trois choses : le ruban de
// classification (résumé + mots-clés générés par le LLM), la source de
// glisser-déposer vers le rail de dossiers, et le menu du CLIC DROIT (ouvrir,
// renommer, déplacer, supprimer). Renommer et supprimer ne vivent QUE là :
// ni crayon ni corbeille sur la carte — une grille de documents n'a pas à
// exposer en permanence les gestes qu'on fait le moins souvent.
//
// Exception assumée : un fichier INTROUVABLE (déplacé, renommé, supprimé) montre
// son bouton « Localiser… » à la place de la vignette. Ce n'est pas un geste
// rare, c'est la seule chose à faire avec ce document tant qu'il n'est pas relié.
import { FileQuestionMark, FileText } from "lucide-react";
import { useRef, useState } from "react";
import { MathText } from "../../components/MathText";
import { useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/button";

import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuSub,
  ContextMenuSubContent,
  ContextMenuSubTrigger,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";

import { pageImageUrl } from "../../api/client";
import type { DocumentSummary } from "../../api/types";
import { useLangStore, useT } from "../../i18n";
import { subjectName } from "../stats/labels";
import { DOC_MIME } from "./dnd";
import type { FlatFolder } from "./folderTree";
import { useLibraryUi } from "./useLibraryUi";

/** Le service a déjà ramené l'horodatage en heure locale : on n'en garde que le
 *  jour, sans re-parser un fuseau et risquer de le décaler une seconde fois. */
function formatDay(value: string, lang: string): string {
  const day = value.slice(0, 10);
  const parsed = new Date(`${day}T00:00:00`);
  return Number.isNaN(parsed.getTime()) ? day : parsed.toLocaleDateString(lang);
}

export function DocumentCard({
  doc,
  folderName,
  folders,
  onKeyword,
  onMove,
  onRename,
  onDelete,
  onRelink,
  relinking = false,
}: {
  doc: DocumentSummary;
  /** Renseigné en mode recherche : le résultat vient peut-être d'un autre dossier. */
  folderName?: string;
  folders: FlatFolder[];
  onKeyword: (keyword: string) => void;
  onMove: (docId: number, folderId: number | null) => void;
  /** Clic droit → « Renommer » : le titre validé (non vide, différent). */
  onRename: (docId: number, title: string) => void;
  /** Clic droit → « Supprimer ». La confirmation est du ressort de l'appelant. */
  onDelete: (doc: DocumentSummary) => void;
  /** « Localiser… » d'un fichier introuvable. Le dialogue (sélecteur,
   *  confirmation, toasts) est celui de `useRelinkDocument`, chez l'appelant. */
  onRelink: (doc: DocumentSummary) => void;
  /** Re-liaison en cours pour ce document. */
  relinking?: boolean;
}) {
  const navigate = useNavigate();
  const t = useT();
  const lang = useLangStore((s) => s.lang);
  const dragging = useLibraryUi((s) => s.draggingDocId === doc.id);
  const setDraggingDocId = useLibraryUi((s) => s.setDraggingDocId);

  // Renommage EN PLACE, comme une ligne du rail de dossiers (FolderRow) : le
  // titre de la carte devient un champ, Entrée valide, Échap annule. Pas de
  // boîte de dialogue — on renomme là où on lit le nom.
  const [renaming, setRenaming] = useState(false);
  const [thumbFailed, setThumbFailed] = useState(false);
  const [draft, setDraft] = useState(doc.title);
  // « Renommer » choisi dans le menu : le champ n'est monté qu'à la FERMETURE
  // complète du menu (`onCloseAutoFocus`), pas au clic. Monté plus tôt, il
  // prenait le focus pendant que le menu se fermait, le piège de focus du
  // menu le lui reprenait, et son `onBlur` validait un titre inchangé avant
  // qu'on ait tapé quoi que ce soit.
  const renameRequested = useRef(false);

  function commitRename() {
    setRenaming(false);
    const title = draft.trim();
    if (title && title !== doc.title) onRename(doc.id, title);
    else setDraft(doc.title);
  }

  const progress = doc.page_count > 0 ? Math.round((doc.last_page / doc.page_count) * 100) : 0;
  const pending = doc.digest_status === "pending" && !doc.summary;
  const importedOn = doc.imported_at ? formatDay(doc.imported_at, lang) : "";
  // Le ruban couvrirait le bouton « Localiser… » de l'encart.
  const showRibbon = !doc.file_missing && (Boolean(doc.summary) || doc.keywords.length > 0 || pending);
  // La vignette est l'image d'une page : elle prend la feuille « vieux papier »
  // du thème sombre (tokens.css, `.page-sheet`), comme dans le lecteur.
  const isPageThumb = !doc.file_missing && doc.extraction_engine !== "code";

  return (
    <ContextMenu>
    <ContextMenuTrigger asChild>
    <div
      className="doc-card"
      // Pendant le renommage, la carte ne se glisse pas : un glissé depuis le
      // champ sélectionnerait du texte ET armerait un déplacement.
      draggable={!renaming}
      data-dragging={dragging ? "true" : undefined}
      onDragStart={(e) => {
        e.dataTransfer.setData(DOC_MIME, String(doc.id));
        e.dataTransfer.setData("text/plain", doc.title);
        e.dataTransfer.effectAllowed = "move";
        setDraggingDocId(doc.id);
      }}
      onDragEnd={() => setDraggingDocId(null)}
      onClick={() => {
        if (!renaming) navigate(`/reader/${doc.id}`);
      }}
      style={{ ...card, opacity: dragging ? 0.45 : 1 }}
    >
      <div className={isPageThumb ? "page-sheet" : undefined} style={isPageThumb ? pageThumbnail : thumbnail}>
        {doc.file_missing ? (
          // Pas de vignette à rendre : le serveur répondrait 410. On dit ce
          // qui se passe, et on propose la seule chose utile à faire.
          <div style={missingThumb}>
            <FileQuestionMark className="size-8" aria-hidden />
            <span style={{ fontWeight: 600, fontSize: 13 }}>{t("library.file_missing")}</span>
            <span style={{ fontSize: 11, color: "var(--muted)", lineHeight: 1.35 }}>
              {t("library.file_missing_hint")}
            </span>
            <Button
              size="sm"
              variant="secondary"
              pending={relinking}
              // Le clic sur la carte ouvre le lecteur : celui-ci ne doit rien ouvrir.
              onClick={(e) => {
                e.stopPropagation();
                onRelink(doc);
              }}
              onKeyDown={(e) => e.stopPropagation()}
            >
              {t("library.locate")}
            </Button>
          </div>
        ) : doc.extraction_engine === "code" ? (
          // Fichier de code : pas d'image de page → vignette dédiée.
          <div style={codeThumb}>
            <span style={{ fontSize: 34 }}>{"</>"}</span>
            <span style={{ fontSize: 11, padding: "0 10px", textAlign: "center", wordBreak: "break-all" }}>
              {doc.title}
            </span>
          </div>
        ) : thumbFailed ? (
          // Vignette impossible (document trop lent pour le moteur PDF, B5, ou
          // page illisible) : le titre à sa place plutôt qu'une image cassée.
          <div style={codeThumb}>
            <FileText size={34} aria-hidden />
            <span style={{ fontSize: 11, padding: "0 10px", textAlign: "center", wordBreak: "break-all" }}>
              {doc.title}
            </span>
          </div>
        ) : (
          <img
            src={pageImageUrl(doc.id, 1, 0.5, doc.content_hash)}
            alt={doc.title}
            loading="lazy"
            draggable={false}
            onError={() => setThumbFailed(true)}
            style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
          />
        )}

        {showRibbon && (
          <div className="doc-ribbon" style={ribbon}>
            {pending ? (
              <div style={pendingText}>{t("library.digest_pending")}</div>
            ) : (
              <>
                {doc.summary && (
                  <div className="doc-summary" style={ribbonText}>
                    <MathText text={doc.summary} />
                  </div>
                )}
                {doc.keywords.length > 0 && (
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 5 }}>
                    {doc.keywords.map((keyword) => (
                      <button
                        key={keyword}
                        className="doc-chip"
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onKeyword(keyword);
                        }}
                        style={chip}
                      >
                        {keyword}
                      </button>
                    ))}
                  </div>
                )}
                {importedOn && <div style={importedText}>{t("library.imported_on", { date: importedOn })}</div>}
              </>
            )}
          </div>
        )}
      </div>

      <div style={{ padding: "var(--space-md)" }}>
        {renaming ? (
          <input
            autoFocus
            aria-label={t("library.doc_rename_title")}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onFocus={(e) => e.target.select()}
            onClick={(e) => e.stopPropagation()}
            onBlur={commitRename}
            onKeyDown={(e) => {
              e.stopPropagation();
              if (e.key === "Enter") commitRename();
              if (e.key === "Escape") {
                setDraft(doc.title);
                setRenaming(false);
              }
            }}
            style={renameInput}
          />
        ) : (
          <div style={title} title={doc.title}>
            {doc.title}
          </div>
        )}
        <div style={{ color: "var(--muted)", fontSize: 12, marginTop: 4 }}>
          {t("home.pages", { n: doc.page_count })}
          {doc.subject ? ` · ${subjectName(t, doc.subject)}` : ""}
        </div>
        {folderName && (
          <div style={{ color: "var(--muted-light)", fontSize: 11, marginTop: 3 }}>
            {t("library.in_folder", { name: folderName })}
          </div>
        )}
        <div style={progressTrack}>
          <div style={{ height: "100%", width: `${progress}%`, background: "var(--accent)", borderRadius: 999 }} />
        </div>

        {/* Seul chemin CLAVIER pour ranger un document : le glisser-déposer n'en
            a aucun. Discret au repos, révélé au survol — mais jamais retiré de
            l'arbre d'accessibilité, sinon il ne servirait plus à rien.

            RESTE UN <select> NATIF, à dessein. Les autres listes de l'app sont
            passées au Select de shadcn, pas celle-ci : son affichage dépend de
            `.card-move` (tokens.css), qui s'appuie sur le `:hover` / `:focus-within`
            de la carte. Un menu en portail se détacherait de la carte à
            l'ouverture, le survol serait perdu et le déclencheur repasserait à
            `opacity: 0` pendant que sa liste est ouverte. Le gain esthétique ne
            vaut pas la perte du seul chemin clavier de rangement. */}
        <select
          className="card-move"
          aria-label={t("library.move_to")}
          title={t("library.move_to")}
          value={doc.folder_id ?? ""}
          onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => e.stopPropagation()}
          onChange={(e) => {
            e.stopPropagation();
            const raw = e.target.value;
            onMove(doc.id, raw === "" ? null : Number(raw));
          }}
          style={moveSelect}
        >
          <option value="">{t("library.move_to_root")}</option>
          {/* Indentation par espaces INSÉCABLES : une <option> replie les
              espaces normaux, l'arborescence deviendrait plate. */}
          {folders.map((folder) => (
            <option key={folder.id} value={folder.id}>
              {" ".repeat(folder.depth * 2) + folder.name}
            </option>
          ))}
        </select>
      </div>
    </div>
    </ContextMenuTrigger>

    {/* Le menu du clic droit. « Déplacer vers… » y double le <select> ci-dessus
        (qui reste le chemin clavier) ; « Renommer » et « Supprimer » n'existent
        QU'ici. */}
    <ContextMenuContent
      onCloseAutoFocus={(e) => {
        if (!renameRequested.current) return;
        renameRequested.current = false;
        // Le focus va au champ, pas à la carte.
        e.preventDefault();
        setDraft(doc.title);
        setRenaming(true);
      }}
    >
      {doc.file_missing && (
        <>
          <ContextMenuItem onSelect={() => onRelink(doc)}>{t("library.locate_file")}</ContextMenuItem>
          <ContextMenuSeparator />
        </>
      )}
      <ContextMenuItem onSelect={() => navigate(`/reader/${doc.id}`)}>
        {t("library.open")}
      </ContextMenuItem>
      <ContextMenuItem
        onSelect={() => {
          renameRequested.current = true;
        }}
      >
        {t("library.rename")}
      </ContextMenuItem>
      <ContextMenuSub>
        <ContextMenuSubTrigger>{t("library.move_to")}</ContextMenuSubTrigger>
        <ContextMenuSubContent>
          <ContextMenuItem
            disabled={doc.folder_id === null}
            onSelect={() => onMove(doc.id, null)}
          >
            {t("library.move_to_root")}
          </ContextMenuItem>
          {folders.map((folder) => (
            <ContextMenuItem
              key={folder.id}
              disabled={doc.folder_id === folder.id}
              onSelect={() => onMove(doc.id, folder.id)}
              style={{ paddingLeft: 8 + folder.depth * 12 }}
            >
              {folder.name}
            </ContextMenuItem>
          ))}
        </ContextMenuSubContent>
      </ContextMenuSub>
      <ContextMenuSeparator />
      <ContextMenuItem variant="destructive" onSelect={() => onDelete(doc)}>
        {t("common.delete")}
      </ContextMenuItem>
    </ContextMenuContent>
    </ContextMenu>
  );
}

// Le survol (soulèvement, mise au premier plan, rapprochement de la vignette,
// dépliage du ruban) vit dans tokens.css (`.doc-card`) : lui seul peut atteindre
// les enfants et doubler le `:hover` d'un `:focus-within` pour le clavier. Tout
// ce que ce survol modifie (position, z-index, ombre, transform) y est déclaré
// AUSSI au repos : un style inline gagnerait contre la règle `:hover` et l'effet
// disparaîtrait.
// La `transition` est dans le même cas depuis que la retombée dure plus
// longtemps que la levée : déclarée ici, elle écraserait la durée de sortie.
const card: React.CSSProperties = {
  background: "var(--surface)",
  border: "1px solid var(--border)",
  borderRadius: "var(--radius-md)",
  overflow: "hidden",
  cursor: "pointer",
};

// Sans fond : celui de `.page-sheet` (tokens.css) porte la teinte de page, et
// un fond en style inline l'emporterait sur la classe.
const pageThumbnail: React.CSSProperties = {
  aspectRatio: "3 / 4",
  overflow: "hidden",
  position: "relative",
};

const thumbnail: React.CSSProperties = {
  ...pageThumbnail,
  background: "var(--bg-alt)",
};

const codeThumb: React.CSSProperties = {
  width: "100%",
  height: "100%",
  display: "flex",
  flexDirection: "column",
  alignItems: "center",
  justifyContent: "center",
  gap: 8,
  background: "var(--surface-soft)",
  color: "var(--muted)",
  fontFamily: "var(--font-mono)",
};

// Encart d'un fichier introuvable : `--warning` dit « à reprendre », pas
// « danger » (cf. tokens.css) — rien n'est perdu, le fichier est ailleurs.
const missingThumb: React.CSSProperties = {
  width: "100%",
  height: "100%",
  display: "flex",
  flexDirection: "column",
  alignItems: "center",
  justifyContent: "center",
  gap: 8,
  padding: "0 14px",
  textAlign: "center",
  background: "var(--warning-soft)",
  color: "var(--warning)",
};

// Ruban translucide. Le fond (`color-mix` sur --surface, qui suit le thème) et
// la borne de hauteur dépliée au survol sont dans tokens.css (`.doc-ribbon`) ;
// seul le flou, qui détache le texte de la page rendue dessous, reste ici.
const ribbon: React.CSSProperties = {
  position: "absolute",
  left: 0,
  right: 0,
  bottom: 0,
  padding: "8px 10px",
  backdropFilter: "blur(6px)",
  WebkitBackdropFilter: "blur(6px)",
  borderTop: "1px solid var(--border)",
};

// Le rognage à 2 lignes et sa levée au survol sont dans tokens.css
// (`.doc-summary`) : ils doivent pouvoir se contredire.
const ribbonText: React.CSSProperties = {
  fontSize: 11,
  lineHeight: 1.35,
  color: "var(--text-soft)",
};

const pendingText: React.CSSProperties = {
  fontSize: 11,
  color: "var(--muted)",
  fontStyle: "italic",
};

// Troncature au repos et libération au survol : tokens.css (`.doc-chip`).
// `--tag` et non `--accent-soft` : en sombre les mots-clés sont neutres, l'or
// se réserve à l'action ; en clair, le jeton pointe toujours sur l'ambre.
const chip: React.CSSProperties = {
  border: "none",
  background: "var(--tag)",
  color: "var(--tag-ink)",
  borderRadius: 999,
  padding: "2px 7px",
  fontSize: 10,
  fontWeight: 600,
  cursor: "pointer",
};

// Ne devient lisible qu'une fois le ruban déplié : au repos il est sous la borne.
const importedText: React.CSSProperties = {
  marginTop: 6,
  fontSize: 10,
  color: "var(--muted)",
};

const title: React.CSSProperties = {
  fontWeight: 600,
  fontSize: 13,
  whiteSpace: "nowrap",
  overflow: "hidden",
  textOverflow: "ellipsis",
};

// Même champ que le renommage d'un dossier (FolderRow.renameInput), à la
// taille du titre : le nom ne doit pas sauter quand il devient éditable.
const renameInput: React.CSSProperties = {
  width: "100%",
  boxSizing: "border-box",
  font: "inherit",
  fontWeight: 600,
  fontSize: 13,
  padding: "2px 6px",
  border: "1px solid var(--accent)",
  borderRadius: "var(--radius-sm)",
  background: "var(--surface)",
  color: "var(--text)",
};

// L'effacement au repos (`opacity: 0`) et sa révélation vivent TOUS DEUX dans
// tokens.css (`.card-move`) : un `opacity: 0` inline l'emporterait sur la règle
// de focus, et l'utilisateur clavier tabulerait vers un contrôle resté invisible.
// `opacity` plutôt que `display: none` pour garder l'élément focalisable et
// lisible par un lecteur d'écran.
const moveSelect: React.CSSProperties = {
  marginTop: 8,
  width: "100%",
  font: "inherit",
  fontSize: 11,
  color: "var(--muted)",
  background: "var(--surface-soft)",
  border: "1px solid var(--border)",
  borderRadius: "var(--radius-sm)",
  padding: "3px 5px",
  cursor: "pointer",
  transition: "opacity var(--anim-fast) var(--ease)",
};

const progressTrack: React.CSSProperties = {
  height: 6,
  borderRadius: 999,
  background: "var(--border)",
  marginTop: 10,
  overflow: "hidden",
};
