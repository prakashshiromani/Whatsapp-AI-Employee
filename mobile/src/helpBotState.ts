// Help Bot chat saaf karne ka registry (audit Critical 2).
// Chat module-level memory me rehti hai taaki screen band karke
// wapas kholo to baat wahi se chale — lekin logout/login par
// dusre business ko purani chat/draft kabhi nahi dikhni chahiye.
// Session yahin se clear bulata hai; HelpBotScreen apna clear
// function register karta hai (circular import bhi nahi banta).
let clearFn: (() => void) | null = null;

export function registerHelpBotClear(fn: (() => void) | null): void {
  clearFn = fn;
}

export function clearHelpBotChat(): void {
  try {
    clearFn?.();
  } catch {
    // Clear fail ho to bhi logout kabhi nahi rukega.
  }
}
