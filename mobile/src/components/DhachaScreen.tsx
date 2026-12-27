// Step 1 ki khaali screen — sirf dhacha hai, asal data Step 3 me aayega.
// Nakli number/data yahan kabhi nahi dikhega (DB-change test).
import { StyleSheet, Text, View } from 'react-native';

import { FxSlide } from './fx';

import { colors, fonts, radius, spacing } from '../theme';

export function DhachaScreen({ title, note }: { title: string; note: string }) {
  return (
    <View style={styles.root}>
      <FxSlide style={styles.card}>
        <Text style={styles.title}>{title}</Text>
        <Text style={styles.note}>{note}</Text>
      </FxSlide>
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    backgroundColor: colors.bg,
    padding: spacing.lg,
  },
  card: {
    backgroundColor: colors.surface,
    borderColor: colors.line,
    borderWidth: 1,
    borderRadius: radius.card,
    padding: spacing.lg,
  },
  title: {
    fontFamily: fonts.heading,
    fontSize: 22,
    color: colors.brandInk,
    marginBottom: spacing.sm,
  },
  note: {
    fontFamily: fonts.body,
    fontSize: 14,
    lineHeight: 21,
    color: colors.muted,
  },
});
