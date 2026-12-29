// Cache-first layer (Step 3 ke liye dhacha taiyaar hai).
//
// Wajah TanStack Query: plan v6 Step 3 me yahi tareeka likha hai —
// tab badalne par purana data turant dikhe, peeche fresh fetch chale.
// Query cache AsyncStorage me persist hoga, taaki app band karke
// kholne par bhi aakhri data turant dikhe (offline me bhi).
// Token yahan kabhi nahi jayega — wo sirf SecureStore me hai.
import AsyncStorage from '@react-native-async-storage/async-storage';
import { QueryClient } from '@tanstack/react-query';
import { createAsyncStoragePersister } from '@tanstack/query-async-storage-persister';

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // 30 second tak data taaza mana jayega — tab switch par
      // dobara fetch nahi, turant wahi screen. Uske baad peeche
      // se fresh aayega, screen rukegi nahi.
      staleTime: 30_000,
      // Cache 24 ghante rakho, taaki kal kholne par bhi pehle
      // aakhri data dikhe, phir fresh.
      gcTime: 24 * 60 * 60 * 1000,
      retry: 1,
    },
  },
});

// v2: v1 cache me kuch infinite-query keys ke neeche purana
// non-infinite data shape pada tha (pages undefined) — usse
// Bookings screen crash hoti thi. Nayi key = purana cache
// apne aap chhoot gaya, fresh data aayega.
export const persister = createAsyncStoragePersister({
  storage: AsyncStorage,
  key: 'm7.query-cache.v2',
});

// Har tab ki query key ek jagah — Step 3 me screens inhi se data lengi.
export const queryKeys = {
  me: ['me'] as const,
  home: ['home'] as const,
  bookings: (date: string) => ['bookings', date] as const,
  approvals: ['approvals'] as const,
  leads: ['leads'] as const,
  booking: (id: number) => ['booking', id] as const,
  notifications: ['notifications'] as const,
  notificationsBadge: ['notifications', 'badge'] as const,
};
