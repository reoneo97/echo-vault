// The star: a reserved "important" tag on the card (review_app api.IMPORTANT), set with an ordinary
// edit event, so it syncs to Obsidian like any other field. "Review starred" filters on it.
export const IMPORTANT = "important";

export const isImportant = (tags?: string[] | null) => !!tags?.includes(IMPORTANT);

export const toggleImportant = (tags: string[] = []) =>
  isImportant(tags) ? tags.filter((t) => t !== IMPORTANT) : [...tags, IMPORTANT];
