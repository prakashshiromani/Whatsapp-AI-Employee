// Voice retry + mic settings button — Audit3 hissa D.
//
// Mic permission na mile ya voice fail ho to pehle sirf message
// aata tha, owner atak jata tha. Ab do saaf raaste: dobara try
// karo, ya phone settings kholo jahan mic permission milti hai.
// Help Bot screen (hissa C wali) me wiring CHANGES.md me hai;
// ye component apne shabd teen bhasha me khud rakhta hai taaki
// i18n file se takrao na ho.
import { Ionicons } from '@expo/vector-icons';
import { Linking, Pressable, StyleSheet, Text, View } from 'react-native';

import type { Lang } from '../i18n';
import { colors, fonts, radius } from '../theme';

const L = {
  retry: { hinglish: 'Dobara bolo', english: 'Try voice again', hindi: 'फिर बोलें' },
  settings: {
    hinglish: 'Mic settings kholo',
    english: 'Open mic settings',
    hindi: 'माइक सेटिंग खोलें',
  },
} as const;

export function VoiceRetryBar({
  lang,
  onRetry,
}: {
  lang: Lang;
  onRetry: () => void;
}) {
  return (
    <View style={styles.row}>
      <Pressable
        onPress={onRetry}
        accessibilityRole="button"
        accessibilityLabel={L.retry[lang]}
        hitSlop={6}
        style={({ pressed }) => [styles.btn, pressed && styles.pressed]}
      >
        <Ionicons name="mic-outline" size={18} color={colors.brandDeep} />
        <Text style={styles.text}>{L.retry[lang]}</Text>
      </Pressable>
      <Pressable
        onPress={() => void Linking.openSettings()}
        accessibilityRole="button"
        accessibilityLabel={L.settings[lang]}
        hitSlop={6}
        style={({ pressed }) => [styles.btn, pressed && styles.pressed]}
      >
        <Ionicons name="settings-outline" size={18} color={colors.brandDeep} />
        <Text style={styles.text}>{L.settings[lang]}</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', gap: 8, flexWrap: 'wrap' },
  btn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    minHeight: 42,
    paddingVertical: 9,
    paddingHorizontal: 12,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  pressed: { backgroundColor: colors.accentSoft },
  text: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
});
