// Web dashboard.css ki animation, native me wahi:
// fxScreen — page aane par daahine se 16px slide + fade, .32s
// fxSlide  — card neeche se 14px uth kar, .3s (card-stagger delay)
// fxPop    — .82 scale se 1.03 hokar 1, .32s
// fxBadge  — badge 1.5x bounce, .45s
// aiPulse  — AI dot ke aas-paas halki ring phailti hai, 2.2s loop
// button:active — dabane par scale .96
import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  AccessibilityInfo,
  Animated,
  Easing,
  Pressable,
  StyleSheet,
  View,
  type LayoutChangeEvent,
  type ViewStyle,
} from 'react-native';

// Phone ki "reduce motion" setting on ho to animation band —
// content seedha dikhe (UI/UX Pro Max pre-delivery checklist).
function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    let alive = true;
    AccessibilityInfo.isReduceMotionEnabled()
      .then((v) => {
        if (alive) setReduced(v);
      })
      .catch(() => undefined);
    const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', setReduced);
    return () => {
      alive = false;
      sub.remove();
    };
  }, []);
  return reduced;
}

const EASE = Easing.bezier(0.2, 0.8, 0.3, 1);

export function FxScreen({ children, style }: { children: ReactNode; style?: ViewStyle }) {
  const v = useRef(new Animated.Value(0)).current;
  const reduced = useReducedMotion();
  useEffect(() => {
    if (reduced) {
      v.setValue(1);
      return;
    }
    v.setValue(0);
    const anim = Animated.timing(v, {
      toValue: 1,
      duration: 320,
      easing: EASE,
      useNativeDriver: true,
    });
    anim.start();
    return () => anim.stop();
  }, [v, reduced]);
  return (
    <Animated.View
      style={[
        styles.flex,
        style,
        {
          opacity: v,
          transform: [{ translateX: v.interpolate({ inputRange: [0, 1], outputRange: [16, 0] }) }],
        },
      ]}
    >
      {children}
    </Animated.View>
  );
}

export function FxSlide({
  children,
  index = 0,
  style,
  onLayout,
}: {
  children: ReactNode;
  index?: number;
  style?: ViewStyle;
  // Bahari wrapper par lagta hai taaki layout.y ScrollView
  // content ke hisaab se mile (section jump chips ke liye).
  onLayout?: (e: LayoutChangeEvent) => void;
}) {
  const v = useRef(new Animated.Value(0)).current;
  const reduced = useReducedMotion();
  useEffect(() => {
    if (reduced) {
      v.setValue(1);
      return;
    }
    const anim = Animated.timing(v, {
      toValue: 1,
      duration: 300,
      delay: Math.min(index, 4) * 90,
      easing: EASE,
      useNativeDriver: true,
    });
    anim.start();
    return () => anim.stop();
  }, [v, index, reduced]);
  // Step 6: lambi list me 8vi row ke baad animation nahi —
  // har row par Animated.View scroll ko bhari karta tha.
  // Pehli rows ka stagger waisa hi dikhta hai.
  if (index > 7) return <View style={style} onLayout={onLayout}>{children}</View>;
  return (
    <Animated.View
      onLayout={onLayout}
      style={[
        style,
        {
          opacity: v,
          transform: [{ translateY: v.interpolate({ inputRange: [0, 1], outputRange: [14, 0] }) }],
        },
      ]}
    >
      {children}
    </Animated.View>
  );
}

export function FxPop({ children, style }: { children: ReactNode; style?: ViewStyle }) {
  const v = useRef(new Animated.Value(0)).current;
  const reduced = useReducedMotion();
  useEffect(() => {
    if (reduced) {
      v.setValue(1);
      return;
    }
    const anim = Animated.sequence([
      Animated.timing(v, { toValue: 1.03, duration: 200, easing: Easing.out(Easing.quad), useNativeDriver: true }),
      Animated.timing(v, { toValue: 1, duration: 120, easing: EASE, useNativeDriver: true }),
    ]);
    anim.start();
    return () => anim.stop();
  }, [v, reduced]);
  return (
    <Animated.View
      style={[
        style,
        {
          opacity: v.interpolate({ inputRange: [0, 0.6, 1], outputRange: [0, 1, 1] }),
          transform: [
            { scale: v.interpolate({ inputRange: [0, 1], outputRange: [0.82, 1] }) },
            { translateY: v.interpolate({ inputRange: [0, 1], outputRange: [6, 0] }) },
          ],
        },
      ]}
    >
      {children}
    </Animated.View>
  );
}

export function AiPulseDot({ color = '#38BDF8', size = 7 }: { color?: string; size?: number }) {
  const v = useRef(new Animated.Value(0)).current;
  const reduced = useReducedMotion();
  useEffect(() => {
    if (reduced) return;
    const loop = Animated.loop(
      Animated.timing(v, { toValue: 1, duration: 2200, easing: Easing.inOut(Easing.ease), useNativeDriver: true }),
    );
    loop.start();
    return () => loop.stop();
  }, [v, reduced]);
  return (
    <View style={{ width: size, height: size }}>
      <Animated.View
        style={{
          position: 'absolute',
          left: -5,
          top: -5,
          width: size + 10,
          height: size + 10,
          borderRadius: (size + 10) / 2,
          backgroundColor: color,
          opacity: v.interpolate({ inputRange: [0, 0.5, 1], outputRange: [0.35, 0, 0.35] }),
          transform: [{ scale: v.interpolate({ inputRange: [0, 0.5, 1], outputRange: [0.6, 1, 0.6] }) }],
        }}
      />
      <View style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: color }} />
    </View>
  );
}

// Web button:active scale .96
export function PressScale({
  children,
  onPress,
  style,
  accessibilityLabel,
  disabled,
  hitSlop,
}: {
  children: ReactNode;
  onPress?: () => void;
  style?: ViewStyle;
  accessibilityLabel?: string;
  disabled?: boolean;
  hitSlop?: number;
}) {
  const v = useRef(new Animated.Value(1)).current;
  const to = (value: number) =>
    Animated.timing(v, { toValue: value, duration: 90, useNativeDriver: true }).start();
  return (
    <Pressable
      onPress={onPress}
      onPressIn={() => to(0.96)}
      onPressOut={() => to(1)}
      disabled={disabled}
      hitSlop={hitSlop}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityState={{ disabled: !!disabled }}
    >
      <Animated.View style={[style, disabled && styles.disabled, { transform: [{ scale: v }] }]}>
        {children}
      </Animated.View>
    </Pressable>
  );
}

const styles = StyleSheet.create({ flex: { flex: 1 }, disabled: { opacity: 0.5 } });
