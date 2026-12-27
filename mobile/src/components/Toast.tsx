// Web toast hu-bahu (dashboard.css #toast): safed floating card,
// nav ke upar beech me, baayein hare gol ghare me tick, ink rang ka
// bold text, neeche se halka pop-in, 3.2 second, pop sound.
// Dark-blue wala purana toast Prakash ko ganda laga (27 Dec 2026).
import { Ionicons } from '@expo/vector-icons';
import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react';
import { Animated, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { playSound, type SoundName } from '../sound';
import { colors, fonts } from '../theme';

interface ToastApi {
  showToast: (text: string, sound?: SoundName | null) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error('useToast ToastProvider ke andar hi chalega');
  return ctx;
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [text, setText] = useState<string | null>(null);
  const v = useRef(new Animated.Value(0)).current;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const insets = useSafeAreaInsets();

  const showToast = useCallback(
    (next: string, sound: SoundName | null = 'pop') => {
      setText(next);
      if (sound) void playSound(sound);
      v.setValue(0);
      // Web: opacity .25s, transform .3s cubic-bezier(.2,1.2,.4,1) —
      // neeche 18px + scale .98 se jagah par halke overshoot ke saath.
      Animated.timing(v, { toValue: 1, duration: 300, useNativeDriver: true }).start();
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => {
        Animated.timing(v, { toValue: 0, duration: 250, useNativeDriver: true }).start(() =>
          setText(null),
        );
      }, 3200);
    },
    [v],
  );

  return (
    <ToastContext.Provider value={{ showToast }}>
      {children}
      {text ? (
        // Web bottom: nav height + 16px; native tab bar 56 + inset.
        <View pointerEvents="none" style={[styles.wrap, { bottom: insets.bottom + 72 }]}>
          <Animated.View
            style={[
              styles.toast,
              {
                opacity: v,
                transform: [
                  { translateY: v.interpolate({ inputRange: [0, 1], outputRange: [18, 0] }) },
                  { scale: v.interpolate({ inputRange: [0, 1], outputRange: [0.98, 1] }) },
                ],
              },
            ]}
          >
            <View style={styles.tickCircle}>
              <Ionicons name="checkmark" size={17} color="#15803D" />
            </View>
            <Text style={styles.text}>{text}</Text>
          </Animated.View>
        </View>
      ) : null}
    </ToastContext.Provider>
  );
}

const styles = StyleSheet.create({
  wrap: { position: 'absolute', left: 16, right: 16, alignItems: 'center' },
  // Web #toast: background surface #fff, color ink #14509E,
  // border 1px #DBEAFE, radius 14, padding 12/16/12/52 (tick ki jagah),
  // font 14 weight 700, shadow 0 12px 32px rgba(15,42,80,.18),
  // max-width min(440px, 100%-32px).
  toast: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    backgroundColor: '#fff',
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 14,
    paddingVertical: 12,
    paddingLeft: 12,
    paddingRight: 16,
    maxWidth: 440,
    shadowColor: '#0F2A50',
    shadowOpacity: 0.18,
    shadowRadius: 16,
    shadowOffset: { width: 0, height: 12 },
    elevation: 8,
  },
  // Web #toast::before: 28px gol, #dcfce7, hare tick ke saath.
  tickCircle: {
    width: 28,
    height: 28,
    borderRadius: 14,
    backgroundColor: '#DCFCE7',
    alignItems: 'center',
    justifyContent: 'center',
  },
  text: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandInk },
});
