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
import { colors, fonts, icon, radius, shadow, touch, type } from '../theme';
import { FxSlide } from './fx';

export function ScreenScroll({
  children,
  refreshing,
  onRefresh,
  query,
}: {
  children: ReactNode;
  refreshing: boolean;
  onRefresh: () => void;
  // Audit 15: cached data hai par taza fetch fail/purana ho to
  // upar saaf banner — purana data current jaisa nahi dikhega.
  query?: { isError: boolean; dataUpdatedAt: number; data?: unknown };
}) {
  const { t } = useI18n();
  const stale =
    !!query?.data &&
    (query.isError ||
      (query.dataUpdatedAt > 0 && Date.now() - query.dataUpdatedAt > 180_000));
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
      {stale ? (
        <View style={styles.staleBanner} accessibilityRole="alert">
          <Ionicons name="cloud-offline-outline" size={18} color={colors.warn} />
          <Text style={styles.staleText}>
            {query?.isError ? t('audit.offline') : t('audit.stale')}
          </Text>
        </View>
      ) : null}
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
      <ActivityIndicator color={colors.brand} size="large" />
      <Text style={styles.mutedText}>{t('common.loading')}</Text>
    </View>
  );
}

export function ErrorCard({ onRetry, message }: { onRetry: () => void; message?: string }) {
  const { t } = useI18n();
  return (
    <View style={[styles.rows, styles.centerCard]}>
      <View style={[styles.stateIcon, styles.stateIconBad]}>
        <Ionicons name="alert-circle-outline" size={icon.lg} color={colors.bad} />
      </View>
      <Text style={styles.emptyBig}>{t('common.something_wrong')}</Text>
      <Text style={styles.mutedText}>{message || t('app.load_error')}</Text>
      <Pressable
        onPress={onRetry}
        accessibilityRole="button"
        accessibilityLabel={t('app.retry')}
        hitSlop={6}
        style={({ pressed }) => [styles.retryBtn, pressed && styles.pressed]}
      >
        <Text style={styles.retryText}>{t('app.retry')}</Text>
      </Pressable>
    </View>
  );
}

export function EmptyCard({
  big,
  sub,
  iconName = 'file-tray-outline',
}: {
  big: string;
  sub?: string;
  iconName?: keyof typeof Ionicons.glyphMap;
}) {
  return (
    <View style={[styles.rows, styles.centerCard]}>
      <View style={styles.stateIcon}>
        <Ionicons name={iconName} size={icon.lg} color={colors.accentDeep} />
      </View>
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
      <Ionicons name={icon} size={17} color={colors.muted} style={styles.noteIcon} />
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
        {count !== undefined ? (
          <Text style={styles.secCount}>{`  ${count}`}</Text>
        ) : null}
      </Text>
      {right ? (
        <Pressable
          onPress={onRight}
          accessibilityRole="button"
          accessibilityLabel={right}
          hitSlop={10}
          style={({ pressed }) => [styles.secRightBtn, pressed && styles.secRightPressed]}
        >
          <Text style={styles.secRight}>{right}</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

// Har akshar ka apna pastel tint (pehle do entry ek hi rang thi,
// isliye aadhe avatar ek jaise lagte the). Sab halke tint + gehra
// fg — letter contrast 4.5:1 se upar.
const INI_COLORS: [string, string][] = [
  ['#E0F2FE', '#075985'],
  ['#EDE9FE', '#5B21B6'],
  ['#CCFBF1', '#115E59'],
  ['#FEF3C7', '#92400E'],
  ['#FCE7F3', '#9D174D'],
];

export const Ini = memo(function Ini({ name, size = 40 }: { name?: string | null; size?: number }) {
  const letter = ((name ?? '').trim()[0] ?? '?').toUpperCase();
  const idx = /[A-Z]/.test(letter) ? (letter.charCodeAt(0) - 65) % 5 : 0;
  const [bg, fg] = INI_COLORS[idx];
  return (
    <View
      style={[
        styles.ini,
        { width: size, height: size, borderRadius: size / 2, backgroundColor: bg },
      ]}
    >
      <Text style={[styles.iniText, { color: fg, fontSize: Math.round(size * 0.42) }]}>{letter}</Text>
    </View>
  );
});

export type BadgeKind = 'ok' | 'bad' | 'hot' | 'warm' | 'cold' | 'info' | 'noshow' | 'done';
const BADGE_COLORS: Record<BadgeKind, [string, string]> = {
  ok: [colors.okBg, colors.ok],
  bad: [colors.badBg, colors.bad],
  hot: [colors.hotBg, colors.hot],
  warm: [colors.warnBg, colors.warn],
  cold: [colors.infoBg, colors.ink3],
  info: [colors.infoBg, colors.info],
  noshow: [colors.warnBg, colors.warn],
  done: [colors.infoBg, colors.ink3],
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

export function money(n: number | null | undefined): string {
  // Data na ho to jhootha ₹0/Free nahi — saaf dash (audit medium).
  if (n === null || n === undefined || !Number.isFinite(n)) return '—';
  return `₹${Math.round(n).toLocaleString('en-IN')}`;
}

export function LoadMoreButton({
  hasMore,
  busy,
  onPress,
}: {
  hasMore: boolean;
  busy?: boolean;
  onPress: () => void;
}) {
  const { t } = useI18n();
  if (!hasMore) return null;
  return (
    <Pressable
      onPress={onPress}
      disabled={busy}
      accessibilityRole="button"
      accessibilityLabel={t('audit.load_more')}
      accessibilityState={{ disabled: !!busy, busy: !!busy }}
      hitSlop={6}
      style={({ pressed }) => [styles.loadMoreBtn, pressed && styles.pressed]}
    >
      {busy ? <ActivityIndicator color={colors.brand} /> : null}
      <Text style={styles.retryText}>
        {busy ? t('audit.loading_more') : t('audit.load_more')}
      </Text>
    </Pressable>
  );
}

// Business timezone helpers (audit 30) — phone timezone nahi.
// Galat/na mile timezone par phone time fallback, crash kabhi nahi.
export function tzParts(iso: string, timeZone?: string | null) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  try {
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: timeZone || undefined,
      year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
      weekday: 'short',
    }).formatToParts(d);
    const get = (k: string) => parts.find((x) => x.type === k)?.value ?? '';
    return {
      date: `${get('year')}-${get('month')}-${get('day')}`,
      hour: Number(get('hour')) % 24,
      minute: Number(get('minute')),
      weekday: get('weekday'),
    };
  } catch {
    return {
      date: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`,
      hour: d.getHours(), minute: d.getMinutes(), weekday: '',
    };
  }
}
export function todayInTz(timeZone?: string | null): string {
  return tzParts(new Date().toISOString(), timeZone)?.date ?? '';
}
export function dateInTz(iso: string, timeZone?: string | null, locale = 'en-IN'): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  try {
    return d.toLocaleDateString(locale, {
      timeZone: timeZone || undefined, day: 'numeric', month: 'short', year: 'numeric',
    });
  } catch {
    return d.toLocaleDateString(locale, { day: 'numeric', month: 'short', year: 'numeric' });
  }
}

export function timeParts(
  iso: string,
  timeZone?: string | null,
): { hm: string; ampm: string } {
  const p = tzParts(iso, timeZone);
  if (!p) return { hm: '—', ampm: '' };
  const ampm = p.hour >= 12 ? 'PM' : 'AM';
  const h = p.hour % 12 || 12;
  return { hm: `${h}:${String(p.minute).padStart(2, '0')}`, ampm };
}

export function relTime(
  iso: string,
  t: (key: string, vars?: Record<string, string>) => string,
): string {
  const secs = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (!Number.isFinite(secs) || secs < 60) return t('common.just_now');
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
    paddingBottom: 96,
    gap: 12,
    width: '100%',
    maxWidth: 560,
    alignSelf: 'center',
  },
  contentSmall: { padding: 12, paddingBottom: 88 },
  h1: { fontFamily: fonts.heading, fontSize: type.h1, color: colors.brandInk, letterSpacing: -0.2 },
  date: { fontFamily: fonts.bodyMedium, fontSize: type.small, color: colors.ink3, marginTop: 3 },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
    ...shadow.card,
  },
  // Loading/empty/error teeno ki ek hi unchai — data aane par
  // layout uchhalta nahi (CLS wala usool).
  centerCard: {
    alignItems: 'center',
    justifyContent: 'center',
    padding: 24,
    gap: 8,
    minHeight: 168,
  },
  stateIcon: {
    width: 52,
    height: 52,
    borderRadius: 26,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 2,
  },
  stateIconBad: { backgroundColor: colors.badBg },
  emptyBig: {
    fontFamily: fonts.bodyBold,
    fontSize: type.cardTitle,
    color: colors.brandInk,
    textAlign: 'center',
  },
  mutedText: {
    fontFamily: fonts.body,
    fontSize: type.small,
    color: colors.ink3,
    textAlign: 'center',
    lineHeight: 20,
  },
  retryBtn: {
    marginTop: 4,
    minHeight: touch.min,
    paddingVertical: 9,
    paddingHorizontal: 14,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  retryText: { fontFamily: fonts.bodyBold, fontSize: type.body, color: colors.brandDeep },
  pressed: { backgroundColor: colors.accentSoft },
  note: {
    flexDirection: 'row',
    gap: 8,
    alignItems: 'flex-start',
    paddingHorizontal: 4,
  },
  noteIcon: { marginTop: 1 },
  noteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: colors.ink3 },
  secHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginTop: 6,
  },
  secTitle: { fontFamily: fonts.bodyBold, fontSize: type.title, color: colors.brandInk },
  secCount: { fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.muted },
  secRightBtn: {
    minHeight: touch.min,
    justifyContent: 'center',
    paddingHorizontal: 8,
    marginRight: -8,
    borderRadius: radius.sm,
  },
  secRightPressed: { backgroundColor: colors.surface2 },
  secRight: { fontFamily: fonts.bodyBold, fontSize: type.small, color: colors.brandDeep },
  ini: { alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  iniText: { fontFamily: fonts.bodyBold },
  badge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    borderRadius: 999,
    paddingVertical: 4,
    paddingHorizontal: 9,
    flexShrink: 0,
  },
  badgeDot: { width: 6, height: 6, borderRadius: 3 },
  badgeText: { fontFamily: fonts.bodyBold, fontSize: type.badge, letterSpacing: 0.2 },
  staleBanner: {
    flexDirection: 'row', gap: 8, alignItems: 'center',
    backgroundColor: colors.warnBg, borderWidth: 1, borderColor: colors.warn,
    borderRadius: radius.md, paddingVertical: 10, paddingHorizontal: 12,
  },
  staleText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: type.small, color: colors.warn, lineHeight: 19 },
  loadMoreBtn: {
    minHeight: 44, flexDirection: 'row', gap: 6, alignItems: 'center', justifyContent: 'center',
    paddingVertical: 9, paddingHorizontal: 14,
    borderRadius: radius.md, borderWidth: 1.5, borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
});
