// Step 6 — koi screen crash ho to poora app band na ho.
// Saaf screen dikhti hai, wajah local log me save hoti hai
// (crashLog.ts), aur "Dobara try karo" se wahi screen phir
// khulne ki koshish hoti hai.
import { Component, type ReactNode } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { logCrash } from '../crashLog';
import { colors, fonts } from '../theme';

type Props = { children: ReactNode };
type State = { crashed: boolean };

export class ErrorBoundary extends Component<Props, State> {
  state: State = { crashed: false };

  static getDerivedStateFromError(): State {
    return { crashed: true };
  }

  componentDidCatch(error: unknown) {
    void logCrash('error-boundary', error);
  }

  render() {
    if (!this.state.crashed) return this.props.children;
    return (
      <View style={styles.root}>
        <View style={styles.card}>
          <Text style={styles.title}>Kuch dikkat aa gayi</Text>
          <Text style={styles.sub}>
            App band nahi hua hai. Dobara try karo, phir bhi aaye to app
            band karke phir kholo.
          </Text>
          <Pressable
            onPress={() => this.setState({ crashed: false })}
            accessibilityRole="button"
            accessibilityLabel="Dobara try karo"
            style={({ pressed }) => [styles.btn, pressed && styles.btnPressed]}
          >
            <Text style={styles.btnText}>Dobara try karo</Text>
          </Pressable>
        </View>
      </View>
    );
  }
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    backgroundColor: colors.bg,
    alignItems: 'center',
    justifyContent: 'center',
    padding: 20,
  },
  card: {
    width: '100%',
    maxWidth: 420,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 20,
    padding: 24,
    gap: 10,
    alignItems: 'center',
  },
  title: {
    fontFamily: fonts.bodyBold,
    fontSize: 18,
    color: colors.brandInk,
    textAlign: 'center',
  },
  sub: {
    fontFamily: fonts.body,
    fontSize: 14,
    lineHeight: 21,
    color: '#45698C',
    textAlign: 'center',
  },
  btn: {
    marginTop: 6,
    minHeight: 48,
    paddingHorizontal: 24,
    borderRadius: 14,
    backgroundColor: colors.brand,
    alignItems: 'center',
    justifyContent: 'center',
  },
  btnPressed: { opacity: 0.85, transform: [{ scale: 0.97 }] },
  btnText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
});
