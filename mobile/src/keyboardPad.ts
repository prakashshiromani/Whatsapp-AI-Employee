// Keyboard khulne par neeche wali typing bar keyboard/tab bar ke
// just upar chipki rahe — beech me khali gap kabhi nahi
// (30 Dec phone bug, dusri baar: typing bar aur tab bar ke beech
// bada khali space).
//
// Gap ki jad: purana hook keyboardDidShow par EK baar naapta tha.
// Us pal tab bar abhi apni keyboard-wali jagah par nahi pahuncha
// hota (window resize / bottom inset baad me lagta hai), isliye
// pad = keyboardHeight - tabBarHeight ban jata tha. Phir tab bar
// keyboard ke upar aa jata, screen (root) khud sikud jati, lekin
// purana pad waisa ka waisa rehta — typing bar utna hi upar
// tairti aur neeche khali gap dikhta. Double-count tha.
//
// Theek hisaab, asal naap se, har layout badlav par dobara:
//   pad = root ka neeche wala kinara - keyboard ka upar wala kinara
// - Tab bar keyboard ke upar hai (root sikud chuki, root ka kinara
//   keyboard se upar) => pad 0, typing bar seedha tab bar ke upar
//   chipki rehti hai, koi gap nahi.
// - Window resize nahi hui (root keyboard ke peeche tak jaati hai)
//   => pad utna hi jitna hissa keyboard ke peeche hai, typing bar
//   seedha keyboard ke upar chipki rehti hai.
// Root ki outer height padding se nahi badalti (flex:1 parent se
// milti hai), isliye onLayout par dobara naapne se loop nahi banta.
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ElementRef,
} from 'react';
import { Keyboard, Platform, View, type KeyboardEvent } from 'react-native';

export function useKeyboardPad() {
  const rootRef = useRef<ElementRef<typeof View> | null>(null);
  const [pad, setPad] = useState(0);
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  // Keyboard ka upar wala kinara (screen coordinates) aur height.
  // Band ho to null — tab pad hamesha 0.
  const keyboardTopRef = useRef<number | null>(null);
  const keyboardHeightRef = useRef(0);
  const rafRef = useRef<number | null>(null);

  const recompute = useCallback(() => {
    const keyboardTop = keyboardTopRef.current;
    if (keyboardTop === null) {
      setPad((p) => (p === 0 ? p : 0));
      return;
    }
    const node = rootRef.current;
    if (!node) {
      // Naap ka node hi nahi — andaze se poori keyboard height
      // mat do, wahi gap banati hai. Root lagte hi onLayout
      // dobara naap lega.
      return;
    }
    node.measureInWindow((_x, y, _w, h) => {
      // Event beech me band ho gaya ho to purana naap na lage.
      if (keyboardTopRef.current === null) return;
      const overlap = Math.round(y + h - keyboardTop);
      // 1px tolerance: kinare barabar hon to pad 0 hi rahe,
      // typing bar tab bar se chipki rahe, baal-bhar gap bhi nahi.
      const next =
        overlap <= 1
          ? 0
          : Math.min(overlap, Math.round(keyboardHeightRef.current));
      setPad((p) => (p === next ? p : next));
    });
  }, []);

  // Layout settle hone ke baad ek baar aur naapo — keyboard event
  // aur tab bar/window resize ka kram har phone par ek jaisa
  // nahi hota.
  const recomputeSoon = useCallback(() => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null;
      recompute();
    });
  }, [recompute]);

  // Root ka size/position badle (tab bar keyboard ke upar aaya,
  // window resize hui, rotation) to usi pal dobara naapo. Yahi
  // woh kadam hai jo double-count wala gap khatam karta hai.
  const onRootLayout = useCallback(() => {
    if (keyboardTopRef.current !== null) recomputeSoon();
  }, [recomputeSoon]);

  useEffect(() => {
    const show = (e: KeyboardEvent) => {
      keyboardTopRef.current = e.endCoordinates.screenY;
      keyboardHeightRef.current = e.endCoordinates.height;
      setKeyboardOpen(true);
      recompute();
      recomputeSoon();
    };
    const hide = () => {
      keyboardTopRef.current = null;
      keyboardHeightRef.current = 0;
      setKeyboardOpen(false);
      setPad(0);
    };
    const subs =
      Platform.OS === 'ios'
        ? [
            Keyboard.addListener('keyboardWillShow', show),
            Keyboard.addListener('keyboardWillChangeFrame', show),
            Keyboard.addListener('keyboardWillHide', hide),
          ]
        : [
            Keyboard.addListener('keyboardDidShow', show),
            Keyboard.addListener('keyboardDidHide', hide),
          ];
    return () => {
      subs.forEach((s) => s.remove());
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, [recompute, recomputeSoon]);

  return { rootRef, pad, onRootLayout, keyboardOpen };
}
