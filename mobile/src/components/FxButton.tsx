// FxButton — FAROS Agency ki "12 Creative Button Interactions" reel
// (Prakash ne 27 Dec 2026 bheji) se liya gaya interaction style,
// hamare web wale light-blue rangon me. Kaala rang copy NAHI kiya —
// rang/design web app jaisa hi hai, sirf dabane ka feel naya hai.
//
// Variants:
//   tap     — Reel ka "Tap" (Ripple): dabane par ungli wali jagah se
//             halki neeli lehar button ke ANDAR phailti hai, bahar
//             kabhi nahi nikalti. Tab bar wala gol half-circle isse
//             alag hai, tab bar ko ye chhoota hi nahi.
//   confirm — Reel ka "Confirm" (Success Transition + Progress
//             Morph): kaam chalte waqt andar progress jaisa fill
//             bharta hai, kaam asal me safal hone par tick wala
//             hara success state, phir wapas normal. Success sirf
//             tab dikhao jab kaam sach me ho gaya ho — nakli tick
//             kabhi nahi. Step 4 ke Approve/Complete/Cancel par
//             yehi variant seedha lagega (state prop se chalega).
//   elastic — Reel ka Elastic/3D Press feel: dabane par halka
//             dabta hai, chhodne par spring se wapas aata hai.
//
// Sirf built-in Animated API, koi nayi dependency nahi. Saari
// animation transform/opacity par hai (native driver, 60fps).
// Phone par reduced-motion on ho to lehar/spring band, button
// seedha kaam karta hai — crash kabhi nahi.
import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  AccessibilityInfo,
  Animated,
  Easing,
  Pressable,
  StyleSheet,
  View,
  type GestureResponderEvent,
  type ViewStyle,
} from 'react-native';

export type FxButtonVariant = 'tap' | 'confirm' | 'elastic';
export type FxButtonState = 'idle' | 'busy' | 'success';

interface FxButtonProps {
  variant: FxButtonVariant;
  onPress?: () => void;
  disabled?: boolean;
  /** confirm variant ka haal: idle / busy (fill bharta hai) / success (tick) */
  state?: FxButtonState;
  /** Button ki asal style (rang, padding, radius) — web wali hi rakho */
  style?: ViewStyle;
  /** Bahar wale Pressable ki style, jaise flex: 1 */
  outerStyle?: ViewStyle;
  /** Lehar ka rang; safed button par halka neela, gradient par safed-ish */
  rippleColor?: string;
  /** Success par bharne wala rang — web --ok-bg soft hara.
      Is par content gehra hara (--ok #15803D) rakho, safed nahi. */
  successColor?: string;
  accessibilityLabel?: string;
  /** Sabse peeche ki parat, jaise web wala gradient (absolute fill) */
  background?: ReactNode;
  /** Normal haal me dikhne wala content (icon + shabd) */
  children: ReactNode;
  /** confirm: kaam chalte waqt ka content (na do to children hi rahega) */
  busyContent?: ReactNode;
  /** confirm: safal hone par tick wala content */
  successContent?: ReactNode;
}

const EASE_OUT = Easing.bezier(0.2, 0.8, 0.3, 1);

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    let alive = true;
    AccessibilityInfo.isReduceMotionEnabled()
      .then((v) => {
        if (alive) setReduced(!!v);
      })
      .catch(() => undefined);
    const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', (v) =>
      setReduced(!!v),
    );
    return () => {
      alive = false;
      sub.remove();
    };
  }, []);
  return reduced;
}

export function FxButton({
  variant,
  onPress,
  disabled,
  state = 'idle',
  style,
  outerStyle,
  rippleColor = 'rgba(29,127,224,0.18)',
  // Web dashboard.css --ok-bg: halka professional hara. Poora
  // button tez hara (#16A34A) Prakash ko ganda laga (27 Dec).
  successColor = '#E7F6EC',
  accessibilityLabel,
  background,
  children,
  busyContent,
  successContent,
}: FxButtonProps) {
  const reducedMotion = useReducedMotion();
  const [size, setSize] = useState({ w: 0, h: 0 });
  const scale = useRef(new Animated.Value(1)).current;
  const pressY = useRef(new Animated.Value(0)).current;
  // Tap lehar: ungli wali jagah + phailna/gayab hona
  const ripple = useRef(new Animated.Value(0)).current;
  const rippleOrigin = useRef({ x: 0, y: 0 });
  const [, setRippleTick] = useState(0);
  // Confirm fill: 0 khaali, 1 poora bhara
  const fill = useRef(new Animated.Value(0)).current;
  const successFade = useRef(new Animated.Value(0)).current;
  const successPop = useRef(new Animated.Value(0.7)).current;

  const isConfirm = variant === 'confirm';
  const busy = isConfirm && state === 'busy';
  const success = isConfirm && state === 'success';
  const locked = !!disabled || busy || success;

  // Confirm fill ka safar: busy me 85% tak dheere, success par 100%
  // turant, idle par wapas 0. 100% sirf asal safalta par bharta hai.
  useEffect(() => {
    if (!isConfirm) return;
    if (state === 'busy') {
      fill.setValue(0);
      Animated.timing(fill, {
        toValue: 0.85,
        duration: reducedMotion ? 0 : 1100,
        easing: Easing.out(Easing.quad),
        useNativeDriver: true,
      }).start();
    } else if (state === 'success') {
      Animated.parallel([
        Animated.timing(fill, {
          toValue: 1,
          duration: reducedMotion ? 0 : 180,
          easing: EASE_OUT,
          useNativeDriver: true,
        }),
        Animated.timing(successFade, {
          toValue: 1,
          duration: reducedMotion ? 0 : 220,
          easing: EASE_OUT,
          useNativeDriver: true,
        }),
        Animated.spring(successPop, {
          toValue: 1,
          friction: 5,
          tension: 160,
          useNativeDriver: true,
        }),
      ]).start();
    } else {
      Animated.parallel([
        Animated.timing(fill, {
          toValue: 0,
          duration: reducedMotion ? 0 : 200,
          useNativeDriver: true,
        }),
        Animated.timing(successFade, {
          toValue: 0,
          duration: reducedMotion ? 0 : 200,
          useNativeDriver: true,
        }),
      ]).start(() => successPop.setValue(0.7));
    }
  }, [isConfirm, state, fill, successFade, successPop, reducedMotion]);

  const onPressIn = (e: GestureResponderEvent) => {
    if (locked) return;
    if (variant === 'tap' && !reducedMotion) {
      rippleOrigin.current = {
        x: e.nativeEvent.locationX,
        y: e.nativeEvent.locationY,
      };
      setRippleTick((n) => n + 1);
      ripple.setValue(0);
      Animated.timing(ripple, {
        toValue: 1,
        duration: 480,
        easing: Easing.out(Easing.quad),
        useNativeDriver: true,
      }).start();
    }
    if (!reducedMotion) {
      // 3D Press feel: halka dabna + 1.5px neeche
      Animated.parallel([
        Animated.timing(scale, {
          toValue: variant === 'elastic' ? 0.94 : 0.97,
          duration: 90,
          easing: EASE_OUT,
          useNativeDriver: true,
        }),
        Animated.timing(pressY, {
          toValue: 1.5,
          duration: 90,
          easing: EASE_OUT,
          useNativeDriver: true,
        }),
      ]).start();
    }
  };

  const onPressOut = () => {
    if (reducedMotion) return;
    Animated.parallel([
      Animated.spring(scale, {
        toValue: 1,
        friction: variant === 'elastic' ? 4 : 6,
        tension: 220,
        useNativeDriver: true,
      }),
      Animated.spring(pressY, {
        toValue: 0,
        friction: 6,
        tension: 220,
        useNativeDriver: true,
      }),
    ]).start();
  };

  const rippleSize = Math.max(size.w, size.h) * 2.2;

  return (
    <Pressable
      onPress={locked ? undefined : onPress}
      onPressIn={onPressIn}
      onPressOut={onPressOut}
      disabled={locked}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityState={{ disabled: locked, busy }}
      style={outerStyle}
    >
      <Animated.View
        onLayout={(e) =>
          setSize({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })
        }
        style={[
          styles.clip,
          style,
          { transform: [{ scale }, { translateY: pressY }] },
        ]}
      >
        {background}
        {/* Confirm: progress fill (baayein se bharta hai) */}
        {isConfirm && size.w > 0 ? (
          <Animated.View
            pointerEvents="none"
            style={[
              styles.fillLayer,
              {
                backgroundColor: 'rgba(255,255,255,0.28)',
                transform: [
                  {
                    translateX: fill.interpolate({
                      inputRange: [0, 1],
                      outputRange: [-size.w, 0],
                    }),
                  },
                ],
              },
            ]}
          />
        ) : null}
        {/* Confirm: success par hara rang poore button par */}
        {isConfirm ? (
          <Animated.View
            pointerEvents="none"
            style={[
              styles.fillLayer,
              { backgroundColor: successColor, opacity: successFade },
            ]}
          />
        ) : null}
        {/* Tap: ungli wali jagah se phailti halki lehar, andar band */}
        {variant === 'tap' && rippleSize > 0 ? (
          <Animated.View
            pointerEvents="none"
            style={{
              position: 'absolute',
              left: rippleOrigin.current.x - rippleSize / 2,
              top: rippleOrigin.current.y - rippleSize / 2,
              width: rippleSize,
              height: rippleSize,
              borderRadius: rippleSize / 2,
              backgroundColor: rippleColor,
              opacity: ripple.interpolate({
                inputRange: [0, 0.25, 1],
                outputRange: [0, 1, 0],
              }),
              transform: [
                {
                  scale: ripple.interpolate({
                    inputRange: [0, 1],
                    outputRange: [0.12, 1],
                  }),
                },
              ],
            }}
          />
        ) : null}
        {success && successContent ? (
          <Animated.View
            style={[styles.contentRow, { transform: [{ scale: successPop }] }]}
          >
            {successContent}
          </Animated.View>
        ) : busy && busyContent ? (
          <View style={styles.contentRow}>{busyContent}</View>
        ) : (
          children
        )}
      </Animated.View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  // Lehar/fill button ke gol kinaron ke andar hi rahe
  clip: { overflow: 'hidden', minHeight: 44 },
  fillLayer: {
    position: 'absolute',
    left: 0,
    right: 0,
    top: 0,
    bottom: 0,
  },
  contentRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
  },
});
