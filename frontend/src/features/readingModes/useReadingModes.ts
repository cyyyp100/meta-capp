// features/readingModes/useReadingModes.ts — Les modes de lecture (lot D).
//
// Le serveur sert les drapeaux de chaque mode (`/api/preferences/reading-modes`) :
// ici, aucun nom de mode n'est comparé, on lit `entry_sas`, `questions`… Le mode
// se règle une fois pour toute l'appli ; le changer depuis la bibliothèque ou
// depuis le badge du lecteur change le même réglage.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type PreferencesPayload, type ReadingModeFlags } from "@/api/client";
import { PREFERENCES_KEY } from "@/features/shell/usePreferences";

export const READING_MODES_KEY = ["reading-modes"] as const;

/** Les drapeaux d'avant les modes : tout est là. Le temps que le catalogue
 *  arrive, le lecteur se comporte comme il l'a toujours fait. */
export const FULL_MODE: ReadingModeFlags = {
  entry_sas: true,
  exit_sas: true,
  questions: true,
  spontaneous: true,
  auto_flashcards: true,
  submodes: ["discret", "normal", "coach"],
};

export function useReadingModes() {
  return useQuery({ queryKey: READING_MODES_KEY, queryFn: api.readingModes, staleTime: 30_000 });
}

/** Le mode courant et ses drapeaux (`loaded` : le catalogue est arrivé). */
export function useCurrentReadingMode(): { key: string; flags: ReadingModeFlags; submode: string; loaded: boolean } {
  const { data } = useReadingModes();
  if (!data) return { key: "", flags: FULL_MODE, submode: "normal", loaded: false };
  return { key: data.current, flags: data.modes[data.current] ?? FULL_MODE, submode: data.submode, loaded: true };
}

export function useSetReadingMode() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (key: string) => api.setPreferences({ reading_mode: key }),
    onSuccess: async (result) => {
      queryClient.setQueryData<PreferencesPayload | undefined>(PREFERENCES_KEY, (previous) =>
        previous ? { ...previous, preferences: result.preferences } : previous,
      );
      await queryClient.invalidateQueries({ queryKey: READING_MODES_KEY });
    },
  });
}
