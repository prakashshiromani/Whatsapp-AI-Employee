// List helpers — Audit3 hissa D.
//
// Approvals key warning ki jad: offset pagination me list badalne
// par wahi id do page me aa jata tha, React duplicate key ki
// chetaavni deta tha aur card galat reuse ho sakta tha. Har
// infinite list ko render se pehle dedupeById se guzaro.
//
// Pagination load-more bache screens (Handoffs/Security/Documents
// jahan backend poori list deta hai): useVisibleCount se pehle
// 30 dikhao, "Aur dikhao" par badhao — poori list ek saath
// render nahi hogi (performance bhi yahi hai).
import { useCallback, useState } from 'react';

export function dedupeById<T extends { id: number | string }>(items: T[]): T[] {
  const seen = new Set<number | string>();
  const out: T[] = [];
  for (const item of items) {
    if (item == null || item.id == null) continue;
    if (seen.has(item.id)) continue;
    seen.add(item.id);
    out.push(item);
  }
  return out;
}

export function useVisibleCount(pageSize = 30) {
  const [count, setCount] = useState(pageSize);
  const showMore = useCallback(
    () => setCount((c) => c + pageSize),
    [pageSize],
  );
  const reset = useCallback(() => setCount(pageSize), [pageSize]);
  const slice = useCallback(
    <T,>(items: T[]): { shown: T[]; hasMore: boolean } => ({
      shown: items.slice(0, count),
      hasMore: items.length > count,
    }),
    [count],
  );
  return { count, showMore, reset, slice };
}
