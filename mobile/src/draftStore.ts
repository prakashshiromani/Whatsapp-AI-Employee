// Session draft bache + unsaved warning — Audit3 hissa D.
//
// Form bharte-bharte app band/call aa jaye to likha hua gayab ho
// jata tha. Draft AsyncStorage me save rehta hai (7 din), screen
// khulne par wapas milta hai, save/submit par saaf ho jata hai.
// Password/token draft me kabhi mat rakho — caller ki zimmedari,
// yahan naam se hi rok hai (password/token/secret wali key save
// nahi hogi).
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useEffect, useRef } from 'react';
import { Alert, BackHandler } from 'react-native';

const PREFIX = 'm7.draft.';
const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;
const BLOCKED = /(password|token|secret|otp)/i;

export async function saveDraft<T extends Record<string, unknown>>(
  screen: string,
  draft: T,
): Promise<void> {
  const safe: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(draft)) {
    if (!BLOCKED.test(key)) safe[key] = value;
  }
  try {
    await AsyncStorage.setItem(
      PREFIX + screen,
      JSON.stringify({ at: Date.now(), draft: safe }),
    );
  } catch {
    // Draft save fail ho to form waisa hi chalega.
  }
}

export async function loadDraft<T>(screen: string): Promise<T | null> {
  try {
    const raw = await AsyncStorage.getItem(PREFIX + screen);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { at?: number; draft?: T };
    if (!parsed.at || Date.now() - parsed.at > MAX_AGE_MS) {
      await clearDraft(screen);
      return null;
    }
    return parsed.draft ?? null;
  } catch {
    return null;
  }
}

export async function clearDraft(screen: string): Promise<void> {
  try {
    await AsyncStorage.removeItem(PREFIX + screen);
  } catch {
    // ignore
  }
}

/**
 * Unsaved warning: dirty form par Android back dabaye to pehle
 * poochho. iOS swipe/back ke liye navigation beforeRemove caller
 * lagayega (wahi dirty flag use karke) — yahan Android hissa hai.
 */
export function useUnsavedBackGuard(
  dirty: boolean,
  labels: { title: string; body: string; stay: string; leave: string },
  onLeave: () => void,
): void {
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const labelsRef = useRef(labels);
  labelsRef.current = labels;
  const leaveRef = useRef(onLeave);
  leaveRef.current = onLeave;

  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (!dirtyRef.current) return false;
      const l = labelsRef.current;
      Alert.alert(l.title, l.body, [
        { text: l.stay, style: 'cancel' },
        { text: l.leave, style: 'destructive', onPress: () => leaveRef.current() },
      ]);
      return true;
    });
    return () => sub.remove();
  }, []);
}
