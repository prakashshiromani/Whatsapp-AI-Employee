// Help Bot chat saaf karne ka registry (audit Critical 2 + C3).
// Chat module-level memory me rehti hai taaki screen band karke
// wapas kholo to baat wahi se chale — lekin logout/login par
// dusre business ko purani chat/draft kabhi nahi dikhni chahiye.
//
// C3 fix: generation-token. Clear hote hi generation badh jata
// hai; HelpBotScreen har request shuru me generation pakadta hai
// aur jawab aane par milata hai — purani generation ka jawab
// (der se aaya draft/reply) phenk diya jata hai, naye session
// ki chat me kabhi nahi judta. Chat ka saved copy bhi yahin
// rehta hai taaki screen band (unmounted) ho tab bhi logout
// par purani chat sach me saaf ho jaye, sirf mounted screen
// par nahi.
let clearFn: (() => void) | null = null;
let sessionExpiredFn: (() => void) | null = null;
let generation = 0;
let savedChat: unknown[] = [];

export function registerHelpBotClear(fn: (() => void) | null): void {
  clearFn = fn;
}

// Session layer (login/navigation wala hissa) yahan apna
// "login screen par le jao" handler register karta hai. Help
// Bot ko 401 mile to chat saaf karke ye bulata hai (H14).
// Handler na ho to notify false lautata hai aur screen owner
// ko saaf hint dikhati hai — dead button nahi banta.
export function registerHelpBotSessionExpired(
  fn: (() => void) | null,
): void {
  sessionExpiredFn = fn;
}

export function notifyHelpBotSessionExpired(): boolean {
  if (!sessionExpiredFn) return false;
  try {
    sessionExpiredFn();
    return true;
  } catch {
    return false;
  }
}

export function getHelpBotGeneration(): number {
  return generation;
}

// Generation badhao — isse pehle shuru hue saare request ke
// jawab bekaar (stale) ho jate hain. Nayi generation lautata hai.
export function bumpHelpBotGeneration(): number {
  generation += 1;
  return generation;
}

export function loadHelpBotChat<T>(): T[] {
  return savedChat as T[];
}

export function saveHelpBotChat(list: unknown[]): void {
  savedChat = list;
}

export function clearHelpBotChat(): void {
  // Pehle generation badhao taaki beech me chalta request
  // jawab laaye bhi to screen use phenk de (C3). Saved chat
  // bhi yahin saaf — screen mounted ho ya na ho.
  bumpHelpBotGeneration();
  savedChat = [];
  try {
    clearFn?.();
  } catch {
    // Clear fail ho to bhi logout kabhi nahi rukega.
  }
}
