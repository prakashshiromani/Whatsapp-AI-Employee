// FxButton — FAROS Agency "12 Button Interactions" reel ke alag-alag
// effects, har button type ko uska apna effect (27 Dec 2026, Prakash:
// "sab me ek hi loading wala animation faltu hai"). Rang web wale
// light-blue / soft-green hi hain, kaala copy nahi.
//
//   confirm   — FAROS "Complete / Success Transition": kaam chalte
//               waqt fill, asal safalta par button sikud kar (morph)
//               tick wale soft-green roop me badalta hai, phir spring
//               se wapas. Booking Done / Mark complete par.
//   liquid    — FAROS "Liquid Fill": neeche se lehar jaisa rang
//               uthta hai. Login par.
//   morph     — FAROS "Progress Morph + Text Roll": neeche patli
//               progress line, shabd roll hokar badalta hai, safalta
//               par tick pop. Approve par (Done se alag).
//   reject    — FAROS "Ripple" + icon shake: dabane par halka
//               jhatka, koi fill nahi, safalta par X pop. Reject par.
//   spotlight — FAROS "Spotlight": ungli wali jagah naram roshni,
//               button halka uthta hai. WhatsApp par.
//   press3d   — FAROS "3D Press": gehra dabna, neeche baithna.
//               Call par.
//   elastic   — FAROS "Elastic": dabkar spring se uchhalna.
//               Change price shortcut par.
//   magnetic  — FAROS "Magnetic": button ungli ki taraf halka
//               khichta hai. Add document shortcut par.
//   roll      — FAROS "Text Roll": shabd upar roll hota hai.
//               See all / Load more par.
//   border    — FAROS "Border Chase": kinare par daudti line.
//               Reschedule par.
//   tap       — FAROS "Ripple": andar phailti lehar. Collection
//               panel / Clear all par.
//
// Success sirf asal backend safalta par (state prop), nakli tick
// kabhi nahi. Busy/success me button lock (double-tap band).
// Sirf Animated API, reduced-motion par sab shaant, button seedha
// kaam karta hai.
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
import AsyncStorage from '@react-native-async-storage/async-storage';

export type FxButtonVariant =
  | 'tap'
  | 'confirm'
  | 'elastic'
  | 'liquid'
  | 'morph'
  | 'reject'
  | 'spotlight'
  | 'press3d'
  | 'magnetic'
  | 'roll'
  | 'border';
export type FxButtonState = 'idle' | 'busy' | 'success';

const STATEFUL: FxButtonVariant[] = ['confirm', 'liquid', 'morph', 'reject', 'border'];

interface FxButtonProps {
  variant: FxButtonVariant;
  onPress?: () => void;
  disabled?: boolean;
  state?: FxButtonState;
  style?: ViewStyle;
  outerStyle?: ViewStyle;
  rippleColor?: string;
  ripple?: boolean;
  successColor?: string;
  accessibilityLabel?: string;
  background?: ReactNode;
  children: ReactNode;
  busyContent?: ReactNode;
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
    // Settings Motion = Kam chuna ho to bhi animation kam.
    AsyncStorage.getItem('m7.motion')
      .then((v) => {
        if (alive && v === 'kam') setReduced(true);
      })
      .catch(() => undefined);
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
  ripple: rippleEnabled = false,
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
  const pressX = useRef(new Animated.Value(0)).current;
  const contentY = useRef(new Animated.Value(0)).current;
  const ripple = useRef(new Animated.Value(0)).current;
  const rippleOrigin = useRef({ x: 0, y: 0 });
  const [, setRippleTick] = useState(0);
  const fill = useRef(new Animated.Value(0)).current;
  const successFade = useRef(new Animated.Value(0)).current;
  const successPop = useRef(new Animated.Value(0.6)).current;
  const morphX = useRef(new Animated.Value(1)).current;
  const busyPulse = useRef(new Animated.Value(1)).current;
  const chase = useRef(new Animated.Value(0)).current;

  const stateful = STATEFUL.includes(variant);
  const busy = stateful && state === 'busy';
  const success = stateful && state === 'success';
  const locked = !!disabled || busy || success;
  const showRipple =
    variant === 'tap' || variant === 'spotlight' || variant === 'reject' || rippleEnabled;

  useEffect(() => {
    if (!stateful) return;
    const d = reducedMotion ? 0 : undefined;
    if (state === 'busy') {
      if (variant === 'confirm' && !reducedMotion) {
        busyPulse.setValue(1);
        Animated.loop(
          Animated.sequence([
            Animated.timing(busyPulse, { toValue: 0.965, duration: 420, easing: Easing.inOut(Easing.quad), useNativeDriver: true }),
            Animated.timing(busyPulse, { toValue: 1, duration: 420, easing: Easing.inOut(Easing.quad), useNativeDriver: true }),
          ]),
        ).start();
      }
      fill.setValue(0);
      Animated.timing(fill, {
        toValue: 0.85,
        duration: d ?? 1100,
        easing: Easing.out(Easing.quad),
        useNativeDriver: true,
      }).start();
      if (variant === 'border' && !reducedMotion) {
        chase.setValue(0);
        Animated.loop(
          Animated.timing(chase, {
            toValue: 1,
            duration: 900,
            easing: Easing.inOut(Easing.quad),
            useNativeDriver: true,
          }),
        ).start();
      }
      if (variant === 'morph' && !reducedMotion) {
        contentY.setValue(14);
        Animated.timing(contentY, {
          toValue: 0,
          duration: 260,
          easing: EASE_OUT,
          useNativeDriver: true,
        }).start();
      }
    } else if (state === 'success') {
      chase.stopAnimation();
      busyPulse.stopAnimation();
      busyPulse.setValue(1);
      const anims: Animated.CompositeAnimation[] = [
        Animated.timing(fill, {
          toValue: 1,
          duration: d ?? 180,
          easing: EASE_OUT,
          useNativeDriver: true,
        }),
        Animated.timing(successFade, {
          toValue: 1,
          duration: d ?? 220,
          easing: EASE_OUT,
          useNativeDriver: true,
        }),
        Animated.spring(successPop, {
          toValue: 1,
          friction: 4.5,
          tension: 170,
          useNativeDriver: true,
        }),
      ];
      // FAROS Complete/Success Transition: pill sikud kar lagbhag
      // gol hota hai, soft-green tick pop hota hai, phir spring se
      // poora khulta hai. Sirf loading fill nahi.
      if (variant === 'confirm' && !reducedMotion) {
        anims.push(
          Animated.sequence([
            Animated.timing(morphX, {
              toValue: 0.58,
              duration: 210,
              easing: EASE_OUT,
              useNativeDriver: true,
            }),
            Animated.delay(140),
            Animated.spring(morphX, {
              toValue: 1,
              friction: 4.2,
              tension: 140,
              useNativeDriver: true,
            }),
          ]),
        );
      }
      Animated.parallel(anims).start();
    } else {
      chase.stopAnimation();
      busyPulse.stopAnimation();
      busyPulse.setValue(1);
      Animated.parallel([
        Animated.timing(fill, { toValue: 0, duration: d ?? 200, useNativeDriver: true }),
        Animated.timing(successFade, {
          toValue: 0,
          duration: d ?? 200,
          useNativeDriver: true,
        }),
      ]).start(() => {
        successPop.setValue(0.6);
        morphX.setValue(1);
      });
    }
  }, [stateful, variant, state, fill, successFade, successPop, morphX, busyPulse, chase, contentY, reducedMotion]);

  const onPressIn = (e: GestureResponderEvent) => {
    if (locked || reducedMotion) return;
    if (showRipple) {
      rippleOrigin.current = {
        x: e.nativeEvent.locationX,
        y: e.nativeEvent.locationY,
      };
      setRippleTick((n) => n + 1);
      ripple.setValue(0);
      Animated.timing(ripple, {
        toValue: 1,
        duration: variant === 'spotlight' ? 620 : 480,
        easing: Easing.out(Easing.quad),
        useNativeDriver: true,
      }).start();
    }
    if (variant === 'reject') {
      // Icon/button ka halka jhatka — "na" wala ishara, circus nahi
      Animated.sequence([
        Animated.timing(pressX, { toValue: -3, duration: 55, useNativeDriver: true }),
        Animated.timing(pressX, { toValue: 3, duration: 70, useNativeDriver: true }),
        Animated.timing(pressX, { toValue: 0, duration: 70, useNativeDriver: true }),
      ]).start();
    }
    if (variant === 'magnetic' && size.w > 0) {
      const dx = Math.max(-4, Math.min(4, (e.nativeEvent.locationX - size.w / 2) / 12));
      const dy = Math.max(-3, Math.min(3, (e.nativeEvent.locationY - size.h / 2) / 8));
      Animated.spring(pressX, { toValue: dx, friction: 5, tension: 200, useNativeDriver: true }).start();
      Animated.spring(pressY, { toValue: dy, friction: 5, tension: 200, useNativeDriver: true }).start();
    }
    if (variant === 'roll') {
      Animated.sequence([
        Animated.timing(contentY, { toValue: -7, duration: 110, easing: EASE_OUT, useNativeDriver: true }),
        Animated.spring(contentY, { toValue: 0, friction: 5, tension: 200, useNativeDriver: true }),
      ]).start();
    }
    const target =
      variant === 'elastic' ? 0.94
      : variant === 'press3d' ? 0.96
      : variant === 'spotlight' ? 1.02
      : variant === 'magnetic' ? 1.01
      : 0.97;
    Animated.timing(scale, { toValue: target, duration: 90, easing: EASE_OUT, useNativeDriver: true }).start();
    if (variant !== 'magnetic') {
      Animated.timing(pressY, {
        toValue: variant === 'press3d' ? 3 : variant === 'spotlight' ? -2 : 1.5,
        duration: 90,
        easing: EASE_OUT,
        useNativeDriver: true,
      }).start();
    }
  };

  const onPressOut = () => {
    if (reducedMotion) return;
    Animated.parallel([
      Animated.spring(scale, {
        toValue: 1,
        friction: variant === 'elastic' ? 3.5 : 6,
        tension: 220,
        useNativeDriver: true,
      }),
      Animated.spring(pressY, { toValue: 0, friction: 6, tension: 220, useNativeDriver: true }),
      Animated.spring(pressX, { toValue: 0, friction: 6, tension: 220, useNativeDriver: true }),
    ]).start();
  };

  const rippleSize = Math.max(size.w, size.h) * (variant === 'spotlight' ? 1.6 : 2.2);

  return (
    <Pressable
      onPress={locked ? undefined : onPress}
      onPressIn={onPressIn}
      onPressOut={onPressOut}
      disabled={locked}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityState={{ disabled: locked, busy }}
      hitSlop={{ top: 6, bottom: 6 }}
      style={outerStyle}
    >
      <Animated.View
        onLayout={(e) =>
          setSize({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height })
        }
        style={[
          styles.clip,
          style,
          {
            transform: [
              { scale: Animated.multiply(scale, busyPulse) },
              { scaleX: morphX },
              { translateY: Animated.add(pressY, contentY) },
              { translateX: pressX },
            ],
          },
        ]}
      >
        {background}
        {/* confirm: baayein se bharta fill (Done ka pasandeeda) */}
        {variant === 'confirm' && size.w > 0 ? (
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
        {/* liquid: neeche se uthti lehar */}
        {variant === 'liquid' && size.h > 0 ? (
          <Animated.View
            pointerEvents="none"
            style={[
              styles.fillLayer,
              {
                backgroundColor: 'rgba(255,255,255,0.30)',
                borderTopLeftRadius: 18,
                borderTopRightRadius: 18,
                transform: [
                  {
                    translateY: fill.interpolate({
                      inputRange: [0, 1],
                      outputRange: [size.h, 0],
                    }),
                  },
                ],
              },
            ]}
          />
        ) : null}
        {/* morph: neeche patli progress line */}
        {variant === 'morph' && size.w > 0 ? (
          <Animated.View
            pointerEvents="none"
            style={{
              position: 'absolute',
              left: 0,
              bottom: 0,
              height: 4,
              width: size.w,
              backgroundColor: 'rgba(255,255,255,0.85)',
              transform: [
                {
                  translateX: fill.interpolate({
                    inputRange: [0, 1],
                    outputRange: [-size.w, 0],
                  }),
                },
              ],
            }}
          />
        ) : null}
        {/* border: kinare par daudti line (busy me) */}
        {variant === 'border' && busy && size.w > 0 ? (
          <Animated.View
            pointerEvents="none"
            style={{
              position: 'absolute',
              top: 0,
              left: 0,
              height: 3,
              width: size.w * 0.45,
              borderRadius: 2,
              backgroundColor: '#1D7FE0',
              transform: [
                {
                  translateX: chase.interpolate({
                    inputRange: [0, 1],
                    outputRange: [-size.w * 0.45, size.w],
                  }),
                },
              ],
            }}
          />
        ) : null}
        {/* success rang (reject me halka laal, baaki soft hara) */}
        {stateful ? (
          <Animated.View
            pointerEvents="none"
            style={[
              styles.fillLayer,
              { backgroundColor: successColor, opacity: successFade },
            ]}
          />
        ) : null}
        {showRipple && rippleSize > 0 ? (
          <Animated.View
            pointerEvents="none"
            style={{
              position: 'absolute',
              left: rippleOrigin.current.x - rippleSize / 2,
              top: rippleOrigin.current.y - rippleSize / 2,
              width: rippleSize,
              height: rippleSize,
              borderRadius: rippleSize / 2,
              backgroundColor:
                variant === 'spotlight' ? 'rgba(56,189,248,0.28)' : rippleColor,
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
            style={[
              styles.contentRow,
              {
                transform: [
                  { scale: successPop },
                  {
                    rotate: successPop.interpolate({
                      inputRange: [0.6, 1],
                      outputRange: ['-14deg', '0deg'],
                    }),
                  },
                ],
              },
            ]}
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
  clip: { overflow: 'hidden', minHeight: 42 },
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
    gap: 6,
  },
});
