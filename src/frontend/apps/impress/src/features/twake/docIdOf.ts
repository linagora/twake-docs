const DOC_PATH =
  /^\/docs\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\/?$/i;

/** The id of a document of this Docs named by its address, null otherwise. */
export const docIdOf = (url: unknown, origin: string): string | null => {
  if (typeof url !== 'string') {
    return null;
  }
  try {
    const parsed = new URL(url);
    if (parsed.origin !== origin) {
      return null;
    }
    return DOC_PATH.exec(parsed.pathname)?.[1].toLowerCase() ?? null;
  } catch {
    return null;
  }
};
