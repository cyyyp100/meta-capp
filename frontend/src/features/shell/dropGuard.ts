// dropGuard.ts — Un fichier ou un lien déposé hors d'une zone prévue n'ouvre rien (B4).
//
// Sans page pour le prendre en charge, le moteur web fait d'un dépôt une
// navigation : un fichier HTML glissé sur la fenêtre native la remplaçait par
// cette page — sans CSP, et avec le pont natif que pywebview réinjecte dans toute
// page chargée. Seules les rangées de dossiers de la bibliothèque acceptent un
// dépôt, et pour leurs propres types (document, dossier) : elles l'annoncent par
// `preventDefault`, que ce garde laisse passer. Tout le reste est refusé, sauf
// du texte glissé dans un champ de saisie. La coque, elle, remplace de toute
// façon une page étrangère par l'appli (`desktop/pywebview_main.py`).

const EDITABLE = "input, textarea, [contenteditable=''], [contenteditable='true']";

function refuses(event: DragEvent): boolean {
  if (event.defaultPrevented) return false; // une zone de l'appli l'a pris en charge
  if (Array.from(event.dataTransfer?.types ?? []).includes("Files")) return true;
  const target = event.target;
  return !(target instanceof Element && target.closest(EDITABLE));
}

export function installDropGuard(target: Window = window): () => void {
  const onDragOver = (event: DragEvent) => {
    if (!refuses(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "none";
  };
  const onDrop = (event: DragEvent) => {
    if (refuses(event)) event.preventDefault();
  };
  target.addEventListener("dragover", onDragOver);
  target.addEventListener("drop", onDrop);
  return () => {
    target.removeEventListener("dragover", onDragOver);
    target.removeEventListener("drop", onDrop);
  };
}
