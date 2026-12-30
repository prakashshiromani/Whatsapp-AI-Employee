// Keyboard khulne par neeche wali typing bar keyboard ke upar
// rahe (30 Dec phone bug: Help Bot me likha hua dikhai nahi
// deta tha, bar keyboard ke peeche chhup jata tha).
//
// KeyboardAvoidingView yahan kaam nahi karta: screen tab bar ke
// upar wale hisse me hai aur Android edge-to-edge me window
// resize nahi hoti, isliye height/padding ka hisaab galat padta
// hai. Iske badle asal naap lete hain — root view ka neeche wala
// kinara keyboard ke upar wale kinare se kitna neeche hai, utni
// hi paddingBottom. Tab bar ho ya na ho, hisaab sahi rehta hai.
import { useEffect, useRef, useState, type ElementRef } from 'react';
import { Keyboard, Platform, View, type KeyboardEvent } from 'react-native';

export function useKeyboardPad() {
  const rootRef = useRef<ElementRef<typeof View> | null>(null);
  const [pad, setPad] = useState(0);

  useEffect(() => {
    const show = (e: KeyboardEvent) => {
      const keyboardTop = e.endCoordinates.screenY;
      const node = rootRef.current;
      if (!node || !keyboardTop) {
        setPad(e.endCoordinates.height);
        return;
      }
      node.measureInWindow((_x, y, _w, h) => {
        setPad(Math.max(0, Math.round(y + h - keyboardTop)));
      });
    };
    const hide = () => setPad(0);
    const showSub = Keyboard.addListener(
      Platform.OS === 'ios' ? 'keyboardWillShow' : 'keyboardDidShow',
      show,
    );
    const hideSub = Keyboard.addListener(
      Platform.OS === 'ios' ? 'keyboardWillHide' : 'keyboardDidHide',
      hide,
    );
    return () => {
      showSub.remove();
      hideSub.remove();
    };
  }, []);

  return { rootRef, pad };
}
