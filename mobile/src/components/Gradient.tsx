// Asal smooth gradient expo-linear-gradient se — rang ke tukde wala
// banded gradient Prakash ko ganda laga (27 Dec 2026), hata diya.
// Web dashboard.css exact: language chip / btn-primary
// linear-gradient(135deg, #4db2f0, #1d7fe0), login-mark/avatar
// linear-gradient(135deg, #1d7fe0, #1668c4).
import { LinearGradient } from 'expo-linear-gradient';
import type { ReactNode } from 'react';
import { StyleSheet, type StyleProp, type ViewStyle } from 'react-native';

export const GRADIENTS = {
  primary: ['#4DB2F0', '#1D7FE0'],
  mark: ['#1D7FE0', '#1668C4'],
  chip: ['#4DB2F0', '#1D7FE0'], // web .more-lang-chips gradient
} as const;

export function Gradient({
  colors: stops,
  style,
  children,
}: {
  colors: readonly string[];
  style?: StyleProp<ViewStyle>;
  children?: ReactNode;
}) {
  return (
    <LinearGradient
      colors={stops as readonly [string, string, ...string[]]}
      start={{ x: 0, y: 0 }}
      end={{ x: 1, y: 1 }}
      style={[styles.root, style]}
    >
      {children}
    </LinearGradient>
  );
}

const styles = StyleSheet.create({
  root: { overflow: 'hidden' },
});
