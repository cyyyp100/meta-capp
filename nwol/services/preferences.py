# services/preferences.py — Réglages d'application (surface /settings).
#
# UNE déclaration, une seule, de ce qu'est un réglage : son nom, ses valeurs
# admises, sa valeur par défaut. Le routeur ne fait que passer un dict ; il ne
# connaît ni les clés ni leurs bornes (cf. CLAUDE.md : la politique vit dans un
# service, jamais dans un routeur).
#
# Pourquoi la base plutôt que le `localStorage` du webview : ces réglages font
# partie des données de l'utilisateur. Le thème choisi, la visite guidée déjà
# faite, l'accord donné pour la vérification de mise à jour — tout cela doit
# survivre à « Restaurer une sauvegarde », et le stockage du navigateur embarqué
# n'est pas dans le fichier `.db` exporté.
#
# La LANGUE n'est pas ici : elle vit sur `user.lang` parce qu'elle pilote aussi
# les prompts LLM (`i18n.set_lang`), et elle garde son endpoint dédié.
from __future__ import annotations

import logging
from dataclasses import dataclass

from config.settings import (
    ASSISTANT_DEFAULT_MODE,
    ASSISTANT_MODES,
    LLM_ECONOMY_AUTO,
    LLM_ECONOMY_CHOICES,
    LLM_MODEL_AUTO,
    LLM_MODEL_CHOICES,
    READING_MODE_DEFAULT,
    READING_MODES_VISIBLE,
)
from db.app_settings import get_settings, set_setting

logger = logging.getLogger("services.preferences")

__all__ = ["PREFERENCES", "get_preferences", "update_preferences", "get_bool", "set_bool"]


@dataclass(frozen=True)
class Pref:
    """Un réglage : sa valeur par défaut et le domaine qui l'accepte.

    `choices=None` + `kind="bool"` décrit un drapeau ; `choices` décrit une
    énumération fermée. Aucun réglage n'est du texte libre : une clé inconnue ou
    une valeur hors domaine est refusée, jamais persistée telle quelle."""

    key: str
    default: str
    kind: str = "enum"
    choices: tuple[str, ...] = ()


PREFERENCES: dict[str, Pref] = {
    # « system » suit le thème de l'OS : c'est l'option qui manquait, et la seule
    # raison pour laquelle `prefers-color-scheme` existait dans tokens.css sans
    # que rien ne puisse la choisir.
    "theme": Pref("theme", "light", choices=("light", "dark", "system")),
    "density": Pref("density", "comfortable", choices=("comfortable", "compact")),
    "text_size": Pref("text_size", "normal", choices=("small", "normal", "large")),
    # Vérification des mises à jour : DÉSACTIVÉE PAR DÉFAUT. C'est le seul appel
    # sortant de l'édition locale ; il ne part jamais sans un oui explicite.
    "updates_check": Pref("updates_check", "false", kind="bool"),
    # Visite guidée du premier lancement : terminée ou refusée, on n'y revient
    # plus sans demande explicite (« Aide ▸ Tutoriel »).
    #
    # UN seul réglage, et plus deux. Il exista un `tour_step` qui mémorisait
    # l'étape la plus avancée, du temps où la visite était une poignée de bulles
    # opportunistes qu'on pouvait reprendre en cours de route. La visite est
    # maintenant un parcours scripté qui emprunte un document de démonstration
    # (`services/onboarding.py`) : ce document est rendu au premier redémarrage,
    # donc une visite interrompue ne peut pas reprendre en son milieu — elle
    # repart de sa première bulle. Un réglage qui prétend le contraire ment.
    #
    # En base et non dans le `localStorage` du webview, pour la raison donnée en
    # tête de fichier : le stockage du navigateur embarqué ne survit pas à une
    # restauration de sauvegarde, et la visite recommencerait chez quelqu'un qui
    # l'a déjà faite.
    "tour_done": Pref("tour_done", "false", kind="bool"),
    # Durée du sas d'entrée avant un PDF, en secondes : le temps du rituel de
    # ralentissement. À la fin, le sas attend — c'est l'élève qui décide d'aller
    # aux cartes. Une énumération et non un nombre libre : aucun réglage n'est
    # du texte libre (cf. `Pref`).
    "entry_sas_s": Pref("entry_sas_s", "60", choices=("30", "60", "120", "180", "300")),
    # Mode de lecture, réglé une fois pour toute l'appli (en-tête de la
    # bibliothèque, badge du lecteur) : ce que vit chaque séance, défini dans
    # config/settings.READING_MODES. Seuls les modes proposés sont admis.
    "reading_mode": Pref("reading_mode", READING_MODE_DEFAULT, choices=READING_MODES_VISIBLE),
    # Sous-mode de Clikoda (discret, normal, coach), en Étude : mémorisé, il
    # repartait sur « normal » à chaque ouverture du lecteur.
    "assistant_submode": Pref("assistant_submode", ASSISTANT_DEFAULT_MODE, choices=ASSISTANT_MODES),
    # L'encart de l'accueil d'une langue qui dit les limites du modèle local et
    # ce que va plus loin la version Pro : masqué une fois pour toutes quand
    # l'apprenant le ferme. Texte statique : aucun appel, rien de bloqué.
    "lang_pro_note_dismissed": Pref("lang_pro_note_dismissed", "false", kind="bool"),
    # Le modèle qui fait tourner Clikoda. « auto » = le plus capable de ceux
    # qu'Ollama a en magasin et que la RAM de la machine peut charger
    # (services/llm_models). Une énumération, et elle n'est pas écrite ici : le
    # vocabulaire EST la table des modèles (config/settings.LLM_MODELS), donc
    # ajouter un modèle suffit — la préférence, le `choices` servi à l'interface
    # et les budgets temps suivent. Un modèle absent ou trop gros reste
    # choisissable : c'est un choix, pas un accident, et `/api/llm/status` dit
    # pourquoi ça ne marchera pas plutôt que de l'interdire.
    "llm_model": Pref("llm_model", LLM_MODEL_AUTO, choices=LLM_MODEL_CHOICES),
    # Le mode économe (config/settings.py, § Mode économe). « auto » le décide
    # d'après le modèle et la RAM (services/llm_models.economy) ; « on » et
    # « off » le forcent, dans les deux sens — une machine de 4 Go qui préfère
    # attendre que perdre l'aide autonome doit pouvoir le dire.
    "llm_economy": Pref("llm_economy", LLM_ECONOMY_AUTO, choices=LLM_ECONOMY_CHOICES),
    # L'encart qui dit, sur l'accueil d'une langue, ce que le plus petit modèle
    # ne sait pas faire et ce que va plus loin la version Pro. Distinct de
    # `lang_pro_note_dismissed` : quelqu'un qui a fermé l'encart général sur une
    # machine de 16 Go, puis tourne sur le palier minuscule, apprend quelque
    # chose de neuf. Texte statique : aucun appel, rien de bloqué.
    "llm_tiny_note_dismissed": Pref("llm_tiny_note_dismissed", "false", kind="bool"),
}


def get_preferences() -> dict[str, str]:
    """Tous les réglages, complétés par leurs valeurs par défaut.

    Une valeur stockée devenue invalide (clé retirée d'une énumération entre deux
    versions) retombe sur le défaut plutôt que de remonter telle quelle."""
    stored = _safe_read()
    return {key: _coerce(pref, stored.get(key)) for key, pref in PREFERENCES.items()}


def update_preferences(patch: dict[str, object]) -> dict[str, str]:
    """Applique un patch partiel et renvoie l'état complet après écriture.

    Lève `ValueError` sur une clé inconnue ou une valeur hors domaine : un
    réglage refusé doit être une erreur visible, pas un silence qui laisse
    l'interface croire qu'elle a enregistré quelque chose."""
    for raw_key, raw_value in (patch or {}).items():
        pref = PREFERENCES.get(str(raw_key))
        if pref is None:
            raise ValueError(f"Réglage inconnu : {raw_key}")
        set_setting(pref.key, _validate(pref, raw_value))
    logger.info("Réglages mis à jour : %s", ", ".join(sorted(map(str, (patch or {})))))
    return get_preferences()


def get_bool(key: str) -> bool:
    """Lecture typée d'un drapeau — le chemin qu'utilisent les services."""
    pref = PREFERENCES[key]
    if pref.kind != "bool":
        raise ValueError(f"{key} n'est pas un drapeau")
    return _coerce(pref, _safe_read().get(key)) == "true"


def set_bool(key: str, value: bool) -> None:
    update_preferences({key: bool(value)})


def _safe_read() -> dict[str, str]:
    try:
        return get_settings()
    except Exception:  # base absente/verrouillée : les défauts font l'affaire
        logger.debug("Lecture des réglages impossible, défauts appliqués", exc_info=True)
        return {}


def _validate(pref: Pref, value: object) -> str:
    # Minuscules : toute valeur admise doit donc être égale à son `.lower()`.
    # Un `Qwen3:1.7B` ajouté à la table rendrait la préférence inécrivable (400)
    # sans que rien d'autre ne le dise — d'où le test dédié (test_preferences).
    if pref.kind == "bool":
        if isinstance(value, bool):
            return "true" if value else "false"
        text = str(value).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return "true"
        if text in ("false", "0", "no", "off"):
            return "false"
        raise ValueError(f"Valeur booléenne attendue pour {pref.key} : {value!r}")
    text = str(value).strip().lower()
    if text not in pref.choices:
        raise ValueError(f"Valeur non admise pour {pref.key} : {value!r}")
    return text


def _coerce(pref: Pref, stored: str | None) -> str:
    if stored is None:
        return pref.default
    try:
        return _validate(pref, stored)
    except ValueError:
        return pref.default
