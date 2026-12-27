// Step 3 shared UI — web dashboard.css ke rang/spacing se.
// .rows safed card radius 14 border line; .ini rang web wale;
// badge rang web wale (ok/bad/hot/warm/cold/info).
import { Ionicons } from '@expo/vector-icons';
import { memo, type ReactNode } from 'react';
import {
  ActivityIndicator,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  useWindowDimensions,
  Text,
  View,
} from 'react-native';

import { useI18n } from '../i18n';
import { colors, fonts, radius } from '../theme';
import { FxSlide } from './fx';

export function ScreenScroll({
  children,
  refreshing,
  onRefresh,
}: {
  children: ReactNode;
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const { width } = useWindowDimensions();
  return (
    <ScrollView
      style={styles.root}
      // Lambi list me screen se bahar wali rows native side par
      // chhup jati hain, scroll halka rehta hai (Step 6).
      removeClippedSubviews
      contentContainerStyle={[
        styles.content,
        // Chhota phone (360 se kam) par kinare ki jagah kam,
        // bada phone/tablet par content beech me simta hua.
        width < 360 && styles.contentSmall,
      ]}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          onRefresh={onRefresh}
          colors={[colors.brand]}
          tintColor={colors.brand}
        />
      }
    >
      {children}
    </ScrollView>
  );
}

export function PageTitle({ title, sub }: { title: string; sub?: string }) {
  return (
    <View>
      <Text style={styles.h1}>{title}</Text>
      {sub ? <Text style={styles.date}>{sub}</Text> : null}
    </View>
  );
}

export function LoadingCard() {
  const { t } = useI18n();
  return (
    <View style={[styles.rows, styles.centerCard]}>
      <ActivityIndicator color={colors.brand} />
      <Text style={styles.mutedText}>{t('common.loading')}</Text>
    </View>
  );
}

export function ErrorCard({ onRetry }: { onRetry: () => void }) {
  const { t } = useI18n();
  return (
    <View style={[styles.rows, styles.centerCard]}>
      <Text style={styles.emptyBig}>{t('common.something_wrong')}</Text>
      <Text style={styles.mutedText}>{t('app.load_error')}</Text>
      <Pressable
        onPress={onRetry}
        accessibilityRole="button"
        accessibilityLabel={t('app.retry')}
        style={({ pressed }) => [styles.retryBtn, pressed && styles.pressed]}
      >
        <Text style={styles.retryText}>{t('app.retry')}</Text>
      </Pressable>
    </View>
  );
}

export function EmptyCard({ big, sub }: { big: string; sub?: string }) {
  return (
    <View style={[styles.rows, styles.centerCard]}>
      <Text style={styles.emptyBig}>{big}</Text>
      {sub ? <Text style={styles.mutedText}>{sub}</Text> : null}
    </View>
  );
}

export function NoteLine({ text, icon = 'information-circle-outline' }: {
  text: string;
  icon?: keyof typeof Ionicons.glyphMap;
}) {
  return (
    <View style={styles.note}>
      <Ionicons name={icon} size={18} color={colors.muted} />
      <Text style={styles.noteText}>{text}</Text>
    </View>
  );
}

export function SectionHead({
  title,
  count,
  right,
  onRight,
}: {
  title: string;
  count?: number;
  right?: string;
  onRight?: () => void;
}) {
  return (
    <View style={styles.secHead}>
      <Text style={styles.secTitle}>
        {title}
        {count !== undefined ? ` (${count})` : ''}
      </Text>
      {right ? (
        <Pressable
          onPress={onRight}
          accessibilityRole="button"
          accessibilityLabel={right}
          hitSlop={8}
        >
          <Text style={styles.secRight}>{right}</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

const INI_COLORS: [string, string][] = [
  ['#E0F2FE', '#075985'],
  ['#E0F2FE', '#14509E'],
  ['#CCFBF1', '#115E59'],
  ['#FEF3C7', '#92400E'],
  ['#DBEAFE', '#14509E'],
];

export const Ini = memo(function Ini({ name, size = 40 }: { name: string; size?: number }) {
  const letter = (name.trim()[0] ?? '?').toUpperCase();
  const idx = /[A-Z]/.test(letter) ? (letter.charCodeAt(0) - 65) % 5 : 0;
  const [bg, fg] = INI_COLORS[idx];
  return (
    <View
      style={[
        styles.ini,
        { width: size, height: size, borderRadius: size / 2, backgroundColor: bg },
      ]}
    >
      <Text style={[styles.iniText, { color: fg }]}>{letter}</Text>
    </View>
  );
});

export type BadgeKind = 'ok' | 'bad' | 'hot' | 'warm' | 'cold' | 'info' | 'noshow' | 'done';
const BADGE_COLORS: Record<BadgeKind, [string, string]> = {
  ok: ['#E7F6EC', '#15803D'],
  bad: ['#FDECEC', '#DC2626'],
  hot: ['#FDEADD', '#C2410C'],
  warm: ['#FEF3D8', '#B45309'],
  cold: ['#E0F2FE', '#45698C'],
  info: ['#E0F2FE', '#1D7FE0'],
  noshow: ['#FEF3D8', '#B45309'],
  done: ['#E0F2FE', '#45698C'],
};

export const Badge = memo(function Badge({ kind, label }: { kind: BadgeKind; label: string }) {
  const [bg, fg] = BADGE_COLORS[kind];
  return (
    <View style={[styles.badge, { backgroundColor: bg }]}>
      <View style={[styles.badgeDot, { backgroundColor: fg }]} />
      <Text style={[styles.badgeText, { color: fg }]}>{label}</Text>
    </View>
  );
});

export function bookingBadgeKind(status: string): BadgeKind {
  // Prakash ka rang faisla (27 Dec, sudhra hua): Confirmed neela,
  // Done ke baad Completed halka hara (--ok-bg/--ok), Cancelled laal.
  if (status === 'confirmed') return 'info';
  if (status === 'completed') return 'ok';
  if (status === 'cancelled') return 'bad';
  return 'noshow';
}

export function money(n: number): string {
  return `₹${Math.round(n).toLocaleString('en-IN')}`;
}

export function timeParts(iso: string): { hm: string; ampm: string } {
  const d = new Date(iso);
  let h = d.getHours();
  const ampm = h >= 12 ? 'PM' : 'AM';
  h = h % 12 || 12;
  return { hm: `${h}:${String(d.getMinutes()).padStart(2, '0')}`, ampm };
}

export function relTime(
  iso: string,
  t: (key: string, vars?: Record<string, string>) => string,
): string {
  const secs = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (secs < 60) return t('common.just_now');
  const mins = Math.floor(secs / 60);
  if (mins < 60) return t('common.minutes_ago', { count: String(mins) });
  const hours = Math.floor(mins / 60);
  if (hours < 24) return t('common.hours_ago', { count: String(hours) });
  return t('common.days_ago', { count: String(Math.floor(hours / 24)) });
}

export { FxSlide };

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  content: {
    padding: 16,
    paddingBottom: 28,
    gap: 12,
    width: '100%',
    maxWidth: 560,
    alignSelf: 'center',
  },
  contentSmall: { padding: 12, paddingBottom: 24 },
  h1: { fontFamily: fonts.heading, fontSize: 26, color: colors.brandInk },
  date: { fontFamily: fonts.body, fontSize: 13, color: '#45698C', marginTop: 2 },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  centerCard: { alignItems: 'center', padding: 24, gap: 8 },
  emptyBig: {
    fontFamily: fonts.bodyBold,
    fontSize: 16,
    color: colors.brandInk,
    textAlign: 'center',
  },
  mutedText: {
    fontFamily: fonts.body,
    fontSize: 13.5,
    color: '#45698C',
    textAlign: 'center',
    lineHeight: 20,
  },
  retryBtn: {
    marginTop: 6,
    minHeight: 44,
    paddingHorizontal: 20,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  retryText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  pressed: { backgroundColor: colors.accentSoft },
  note: {
    flexDirection: 'row',
    gap: 8,
    alignItems: 'flex-start',
    paddingHorizontal: 4,
  },
  noteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  secHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginTop: 6,
  },
  secTitle: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  secRight: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: colors.brand },
  ini: { alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  iniText: { fontFamily: fonts.bodyBold, fontSize: 16 },
  badge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    borderRadius: 999,
    paddingVertical: 3,
    paddingHorizontal: 9,
    flexShrink: 0,
  },
  badgeDot: { width: 6, height: 6, borderRadius: 3 },
  badgeText: { fontFamily: fonts.bodyBold, fontSize: 11.5 },
});
