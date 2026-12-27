// More menu — web dashboard ke more.html + i18n English se hu-bahu:
// group, order, naam, sub-line, icon sab web jaise. Har item abhi
// dhacha screen kholta hai, asal data baad wale step me.
import { Ionicons } from '@expo/vector-icons';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { colors, fonts, radius } from '../theme';

export type MoreItem = { title: string; sub: string; icon: keyof typeof Ionicons.glyphMap };

const GROUPS: { label: string; items: MoreItem[] }[] = [
  {
    label: 'Daily work',
    items: [
      { title: 'Handoff Queue', sub: 'Things the AI left for you', icon: 'people-outline' },
      { title: 'Services & Price', sub: 'Change prices, service turn on or off', icon: 'pricetag-outline' },
      { title: 'Documents', sub: 'Upload PDFs, teach the AI', icon: 'document-text-outline' },
    ],
  },
  {
    label: 'Check',
    items: [
      { title: 'Report', sub: 'Collection, top services, AI cost', icon: 'bar-chart-outline' },
      { title: 'Evals', sub: "Checking the AI's replies", icon: 'clipboard-outline' },
      { title: 'Security check', sub: 'See failed logins and trick attempts', icon: 'shield-checkmark-outline' },
      { title: 'Test Chat', sub: 'Test the AI employee yourself', icon: 'chatbubble-outline' },
    ],
  },
  {
    label: 'Account',
    items: [
      { title: 'Settings', sub: 'Hours, discount, sound', icon: 'settings-outline' },
      { title: 'Review setup', sub: 'The 4 onboarding steps', icon: 'shield-outline' },
    ],
  },
];

export const MORE_ITEMS: MoreItem[] = GROUPS.flatMap((g) => g.items);

export function MoreScreen({ onOpen }: { onOpen: (item: MoreItem) => void }) {
  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.sheet}>
      <Text style={styles.head}>More</Text>
      {GROUPS.map((group) => (
        <View key={group.label}>
          <Text style={styles.groupLabel}>{group.label}</Text>
          {group.items.map((item) => (
            <Pressable
              key={item.title}
              onPress={() => onOpen(item)}
              accessibilityRole="button"
              accessibilityLabel={item.title}
              style={styles.row}
            >
              <View style={styles.iconBox}>
                <Ionicons name={item.icon} size={19} color={colors.accentDeep} />
              </View>
              <View style={styles.main}>
                <Text style={styles.title}>{item.title}</Text>
                <Text style={styles.sub}>{item.sub}</Text>
              </View>
              <Ionicons name="chevron-forward" size={18} color={colors.faint} />
            </Pressable>
          ))}
        </View>
      ))}

      <Text style={styles.groupLabel}>App language</Text>
      <View style={styles.chipRow}>
        {['Hinglish', 'English', 'Hindi'].map((lang) => (
          <View key={lang} style={[styles.chip, lang === 'English' && styles.chipActive]}>
            <Text style={[styles.chipText, lang === 'English' && styles.chipTextActive]}>{lang}</Text>
          </View>
        ))}
      </View>
      <Text style={styles.note}>
        Language is fixed to English for now. Switching will be added after login.
      </Text>

      <Pressable
        onPress={() => onOpen({ title: 'Log out', sub: 'Leave the dashboard', icon: 'log-out-outline' })}
        accessibilityRole="button"
        accessibilityLabel="Log out"
        style={styles.row}
      >
        <View style={styles.iconBox}>
          <Ionicons name="log-out-outline" size={19} color={colors.accentDeep} />
        </View>
        <View style={styles.main}>
          <Text style={styles.title}>Log out</Text>
          <Text style={styles.sub}>Leave the dashboard</Text>
        </View>
      </Pressable>
      <Text style={styles.note}>
        Every item is a layout for now. Real data and settings will come in a later step.
      </Text>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  // Web .more-sheet: safed, radius 20, padding 14.
  sheet: {
    backgroundColor: colors.surface,
    borderRadius: 20,
    borderWidth: 1,
    borderColor: colors.line,
    margin: 12,
    padding: 14,
  },
  head: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brandInk, marginHorizontal: 4, marginBottom: 2 },
  // Web .more-group-label: 11.5px, 800, uppercase, muted.
  groupLabel: {
    fontFamily: fonts.bodyBold,
    fontSize: 11.5,
    letterSpacing: 0.8,
    textTransform: 'uppercase',
    color: colors.muted,
    marginTop: 16,
    marginHorizontal: 6,
    marginBottom: 2,
  },
  // Web .more-opt: min-height 58, padding 10, radius 14, koi border nahi.
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    borderRadius: radius.card,
    padding: 10,
    minHeight: 58,
  },
  iconBox: {
    width: 36,
    height: 36,
    borderRadius: 10,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  main: { flex: 1, gap: 1 },
  title: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.ink2 },
  sub: { fontFamily: fonts.bodyMedium, fontSize: 12.5, color: colors.muted },
  chipRow: { flexDirection: 'row', gap: 8, marginHorizontal: 6, marginTop: 6 },
  chip: {
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 999,
    paddingVertical: 6,
    paddingHorizontal: 14,
  },
  chipActive: { backgroundColor: colors.brand, borderColor: colors.brand },
  chipText: { fontFamily: fonts.bodySemi, fontSize: 13, color: colors.muted },
  chipTextActive: { color: '#fff' },
  note: {
    fontFamily: fonts.body,
    fontSize: 12.5,
    color: colors.muted,
    marginHorizontal: 6,
    marginTop: 8,
  },
});
