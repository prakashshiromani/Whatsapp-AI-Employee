// Offline write queue — Audit3 hissa D.
//
// Net band ho to owner ka kaam (booking done, approval, price
// badlav) gayab ho jata tha. Ab write pehle queue me save hota
// hai (AsyncStorage, app band ho jaye tab bhi bacha rahe), net
// aate hi ek-ek karke bhejta hai.
//
// Niyam:
// - Har item par idempotencyKey hai — dobara bhejne par server
//   wahi kaam do baar na kare (header bhejna caller/sender ka
//   kaam hai, key yahan banti aur save rehti hai).
// - Order waisa hi rehta hai jaisa owner ne kiya tha; ek item
//   fail (server ne mana kiya, 4xx) ho to wo dead list me jata
//   hai aur baaki aage badhte hain — ek kharab item poori queue
//   nahi rokega. Net wala fail (sender throw kare bina status)
//   par flush rukta hai, item queue me rehta hai.
// - Queue seemit hai (100) — usse zyada par saaf error, chupke
//   se purana kaam kabhi nahi udta.
// Wiring: api/client.ts (hissa A/C wala) ke write raaste me
// net-fail par enqueueWrite(...) aur App.tsx me net aane par
// flushQueue(sender) — CHANGES.md me exact jagah likhi hai.
import AsyncStorage from '@react-native-async-storage/async-storage';

const KEY = 'm7.offline-write-queue.v1';
const DEAD_KEY = 'm7.offline-write-dead.v1';
export const MAX_QUEUE = 100;

export interface QueuedWrite {
  id: string;
  method: 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  path: string;
  body?: unknown;
  idempotencyKey: string;
  label: string;
  createdAt: number;
  attempts: number;
}

export type WriteSender = (item: QueuedWrite) => Promise<void>;

let cache: QueuedWrite[] | null = null;
let flushing = false;

function makeId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

async function load(): Promise<QueuedWrite[]> {
  if (cache) return cache;
  try {
    const raw = await AsyncStorage.getItem(KEY);
    const parsed = raw ? (JSON.parse(raw) as QueuedWrite[]) : [];
    cache = Array.isArray(parsed) ? parsed : [];
  } catch {
    cache = [];
  }
  return cache;
}

async function save(): Promise<void> {
  try {
    await AsyncStorage.setItem(KEY, JSON.stringify(cache ?? []));
  } catch {
    // Save fail ho to bhi memory wali queue is session me chalegi.
  }
}

export async function pendingWrites(): Promise<QueuedWrite[]> {
  return [...(await load())];
}

export async function enqueueWrite(
  input: Omit<QueuedWrite, 'id' | 'idempotencyKey' | 'createdAt' | 'attempts'> &
    Partial<Pick<QueuedWrite, 'idempotencyKey'>>,
): Promise<QueuedWrite> {
  // Password/token/secret wala body queue me kabhi nahi —
  // AsyncStorage plain hai, wahan ye rakhna suraksha tod hai.
  const bodyObj =
    input.body && typeof input.body === 'object'
      ? (input.body as Record<string, unknown>)
      : {};
  if (
    Object.keys(bodyObj).some((k) =>
      /(password|token|secret|otp)/i.test(k),
    )
  ) {
    throw new Error('Ye kaam net ke bina save nahi ho sakta.');
  }
  const queue = await load();
  if (queue.length >= MAX_QUEUE) {
    throw new Error(
      'Bahut saara kaam net ke intezaar me hai. Net aane par pehle wo bhej do.',
    );
  }
  const item: QueuedWrite = {
    ...input,
    id: makeId(),
    idempotencyKey: input.idempotencyKey ?? makeId(),
    createdAt: Date.now(),
    attempts: 0,
  };
  queue.push(item);
  cache = queue;
  await save();
  return item;
}

function isServerRefusal(error: unknown): boolean {
  const status = (error as { status?: number } | null)?.status;
  return typeof status === 'number' && status >= 400 && status < 500;
}

export async function flushQueue(
  sender: WriteSender,
): Promise<{ sent: number; dead: number; remaining: number }> {
  if (flushing) {
    return { sent: 0, dead: 0, remaining: (await load()).length };
  }
  flushing = true;
  let sent = 0;
  let dead = 0;
  try {
    const queue = await load();
    while (queue.length) {
      const item = queue[0];
      item.attempts += 1;
      try {
        await sender(item);
        queue.shift();
        sent += 1;
        cache = queue;
        await save();
      } catch (error) {
        if (isServerRefusal(error)) {
          queue.shift();
          dead += 1;
          cache = queue;
          await save();
          try {
            const raw = await AsyncStorage.getItem(DEAD_KEY);
            const deadList = raw ? (JSON.parse(raw) as unknown[]) : [];
            deadList.push({ ...item, failedAt: Date.now() });
            await AsyncStorage.setItem(
              DEAD_KEY,
              JSON.stringify(deadList.slice(-50)),
            );
          } catch {
            // Dead list save fail — asal queue aage badhna zyada zaroori.
          }
          continue;
        }
        cache = queue;
        await save();
        break; // net abhi bhi band lagta hai, order bachakar ruko
      }
    }
    return { sent, dead, remaining: queue.length };
  } finally {
    flushing = false;
  }
}
