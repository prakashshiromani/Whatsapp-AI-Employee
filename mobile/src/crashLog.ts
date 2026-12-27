// Step 6 crash report — bina account/paise ke local log.
// App crash ho to wajah phone par hi save ho jati hai (aakhri 20),
// taaki baad me padh kar fix ho sake. Sentry jaisa bahar bhejne
// wala setup account maangta hai, wo alag se hoga — yahan nakli
// setup nahi hai, sirf asal local log hai.
import AsyncStorage from '@react-native-async-storage/async-storage';

const KEY = 'm7.crash_log';
const MAX = 20;

export async function logCrash(source: string, error: unknown): Promise<void> {
  try {
    const entry = {
      at: new Date().toISOString(),
      source,
      message: error instanceof Error ? error.message : String(error),
      stack: error instanceof Error ? (error.stack ?? '').slice(0, 2000) : '',
    };
    const raw = await AsyncStorage.getItem(KEY);
    const list: unknown[] = raw ? (JSON.parse(raw) as unknown[]) : [];
    list.unshift(entry);
    await AsyncStorage.setItem(KEY, JSON.stringify(list.slice(0, MAX)));
  } catch (e) {
    console.warn('[crashLog] log save fail', e);
  }
}

let installed = false;

// JS ki woh galti jo kahin pakdi nahi gayi — log karke purane
// handler ko de do, taaki dev me laal screen waisa hi dikhe aur
// vyavhaar na badle.
export function installGlobalCrashLogger(): void {
  if (installed) return;
  installed = true;
  const utils = (
    globalThis as {
      ErrorUtils?: {
        getGlobalHandler?: () => (error: unknown, isFatal?: boolean) => void;
        setGlobalHandler?: (
          handler: (error: unknown, isFatal?: boolean) => void,
        ) => void;
      };
    }
  ).ErrorUtils;
  if (!utils?.setGlobalHandler) return;
  const previous = utils.getGlobalHandler?.();
  utils.setGlobalHandler((error, isFatal) => {
    void logCrash(isFatal ? 'global-fatal' : 'global', error);
    previous?.(error, isFatal);
  });
}
