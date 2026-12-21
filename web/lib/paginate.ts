export const PAGE_SIZE = 24;

/** 1-based pagination. An empty list is one empty page; `page` is clamped to [1, pages]. */
export function paginate<T>(items: T[], page: number, size = PAGE_SIZE): { items: T[]; pages: number } {
  const pages = Math.max(1, Math.ceil(items.length / size));
  const p = Math.min(pages, Math.max(1, Math.trunc(page) || 1));
  return { items: items.slice((p - 1) * size, p * size), pages };
}
