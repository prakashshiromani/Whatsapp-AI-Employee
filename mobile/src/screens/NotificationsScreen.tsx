// Notifications — Prakash ki sabse badi shikayat web par yahi slow
// thi. Native me cache-first: purani list turant, fresh peeche se,
// pagination 30 (max 50 backend par), badge alag halke endpoint se.
// Groups web jaise: Needs action / New / Earlier. Step 4: Clear
// all asal backend se, row tap par pehle mark-read phir link khulta
// hai (web data-notif-read jaisa).
//
// Audit3 hissa D: offset pagination me list badalne par wahi id
// do page me aa sakta tha (duplicate key warning) — dedupeById.
// Type rang contrast: halke tint par gehra fg (4.5:1 se upar).
import { Ionicons } from '@expo/vector-icons';
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { api, type NotificationItem } from '../api/client';
import { queryKeys } from '../cache/queryClient';
import {
  ActionSheet,
  refreshAfterAction,
  useActionError,
} from '../components/ActionUi';
import {
  EmptyCard,
  ErrorCard,
  LoadingCard,
  PageTitle,
  relTime,
  ScreenScroll,
  SectionHead,
} from '../components/DataUi';
import { FxButton } from '../components/FxButton';
import { useToast } from '../components/Toast';
import { useI18n } from '../i18n';
import { dedupeById } from '../listHelpers';
import { colors, fonts, radius } from '../theme';

const TYPE_ICONS: Record<string, keyof typeof Ionicons.glyphMap> = {
  approval: 'checkmark-circle-outline',
  handoff: 'people-outline',
  lead: 'flame-outline',
  booking: 'calendar-outline',
  job: 'alert-circle-outline',
  delivery: 'alert-circle-outline',
};
const TYPE_COLORS: Record<string, [string, string]> = {
  approval: ['#FEF3D8', '#92400E'],
  handoff: ['#E0F2FE', '#0369A1'],
  lead: ['#FDEADD', '#9A3412'],
  booking: ['#E7F6EC', '#166534'],
  job: ['#FDECEC', '#B91C1C'],
  delivery: ['#FDECEC', '#B91C1C'],
};

export function NotificationsScreen({
  onOpenLink,
}: {
  onOpenLink: (link: string) => void;
}) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [clearConfirm, setClearConfirm] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [doneBusy, setDoneBusy] = useState<number | null>(null);
  const q = useInfiniteQuery({
    queryKey: queryKeys.notifications,
    queryFn: ({ pageParam }) => api.notifications(30, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) =>
      last?.has_more ? (last.offset ?? 0) + (last.items?.length ?? 0) : undefined,
  });
  // Step 6: har render par poori list dobara na bante — sirf
  // naya data aane par groups bante hain.
  const { action, fresh, old } = useMemo(() => {
    const items = dedupeById(q.data?.pages.flatMap((p) => p.items) ?? []);
    return {
      action: items.filter(
        (n) => n.unread && (n.type === 'approval' || n.type === 'handoff'),
      ),
      fresh: items.filter(
        (n) => n.unread && n.type !== 'approval' && n.type !== 'handoff',
      ),
      old: items.filter((n) => !n.unread),
    };
  }, [q.data]);

  const group = (title: string, list: NotificationItem[]) =>
    list.length ? (
      <View key={title}>
        <SectionHead title={title} count={list.length} />
        <View style={styles.rows}>
          {list.map((n, i) => {
            const [bg, fg] = TYPE_COLORS[n.type] ?? [colors.accentSoft, colors.brandDeep];
            return (
              <Pressable
                key={`notif-${n.id}`}
                onPress={() => void openItem(n)}
                accessibilityRole="button"
                accessibilityLabel={n.title}
                style={({ pressed }) => [
                  styles.row,
                  i < list.length - 1 && styles.rowBorder,
                  n.unread && styles.unreadRow,
                  pressed && styles.pressed,
                ]}
              >
                <View style={[styles.iconBox, { backgroundColor: bg }]}>
                  <Ionicons
                    name={TYPE_ICONS[n.type] ?? 'notifications-outline'}
                    size={19}
                    color={fg}
                  />
                </View>
                <View style={styles.main}>
                  <Text style={styles.title}>{n.title}</Text>
                  {n.body ? (
                    <Text style={styles.body}>
                      {n.body}
                    </Text>
                  ) : null}
                  {doneCheckId(n.link) ? (
                    <View style={styles.doneRow}>
                      <Pressable
                        disabled={doneBusy === n.id}
                        onPress={() => void markDone(n, 'completed')}
                        accessibilityRole="button"
                        accessibilityLabel={t('notif.done')}
                        hitSlop={6}
                        style={[styles.doneBtn, styles.doneBtnYes]}
                      >
                        <Text style={styles.doneBtnYesText}>{t('notif.done')}</Text>
                      </Pressable>
                      <Pressable
                        disabled={doneBusy === n.id}
                        onPress={() => void markDone(n, 'no_show')}
                        accessibilityRole="button"
                        accessibilityLabel={t('notif.nahi_aaya')}
                        hitSlop={6}
                        style={[styles.doneBtn, styles.doneBtnNo]}
                      >
                        <Text style={styles.doneBtnNoText}>{t('notif.nahi_aaya')}</Text>
                      </Pressable>
                    </View>
                  ) : null}
                </View>
                <Text style={styles.when}>{relTime(n.created_at, t)}</Text>
                {n.unread ? <View style={styles.dot} /> : null}
              </Pressable>
            );
          })}
        </View>
      </View>
    ) : null;

  const total = q.data?.pages[0]?.total ?? action.length + fresh.length + old.length;

  const openingRef = useRef<number | null>(null);
  async function openItem(n: NotificationItem) {
    if (openingRef.current === n.id) return;
    openingRef.current = n.id;
    try {
    if (n.unread) {
      try {
        await api.notificationRead(n.id);
      } catch (e) {
        showToast(actionError(e), 'error');
      }
      refreshAfterAction(qc);
    }
    onOpenLink(n.link);
    } finally {
      setTimeout(() => { openingRef.current = null; }, 600);
    }
  }

  function doneCheckId(link: string): number | null {
    const m = /done_check=(\d+)/.exec(link || '');
    return m ? Number(m[1]) : null;
  }

  async function markDone(n: NotificationItem, status: 'completed' | 'no_show') {
    const apptId = doneCheckId(n.link);
    if (!apptId || doneBusy === n.id) return;
    setDoneBusy(n.id);
    try {
      await api.bookingStatus(apptId, status);
      if (n.unread) {
        try { await api.notificationRead(n.id); } catch { /* mark ho gaya, read baad me */ }
      }
      showToast(t(status === 'completed' ? 'app.booking_completed' : 'app.booking_no_show'), 'pop');
    } catch (e) {
      showToast(actionError(e), 'error');
    }
    setDoneBusy(null);
    refreshAfterAction(qc);
  }

  async function clearAll() {
    if (clearing) return;
    setClearing(true);
    try {
      await api.notificationsClearAll();
      showToast(t('msg.notifications_cleared'), 'pop');
    } catch (e) {
      showToast(actionError(e), 'error');
    }
    setClearing(false);
    refreshAfterAction(qc);
  }

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <View style={styles.headRow}>
        <View style={styles.headMain}>
          <PageTitle title={t('notifications.title')} sub={t('notifications.sub')} />
        </View>
        {total ? (
          <FxButton
            variant="tap"
            rippleColor="rgba(220,38,38,0.14)"
            onPress={() => setClearConfirm(true)}
            disabled={clearing}
            accessibilityLabel={t('notifications.clear_all')}
            style={styles.clearBtn}
          >
            <Text style={styles.clearText}>{t('notifications.clear_all')}</Text>
          </FxButton>
        ) : null}
      </View>
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {q.data && total === 0 ? (
        <EmptyCard big={t('notifications.empty')} sub={t('notifications.empty_sub')} />
      ) : null}
      {group(t('notifications.action_group'), action)}
      {group(t('notifications.new_group'), fresh)}
      {group(t('notifications.old_group'), old)}
      {q.hasNextPage ? (
        <FxButton
          variant="roll"
          onPress={() => void q.fetchNextPage()}
          disabled={q.isFetchingNextPage}
          accessibilityLabel={t('app.load_more')}
          style={styles.moreBtn}
        >
          <Text style={styles.moreText}>
            {q.isFetchingNextPage ? t('common.loading') : t('app.load_more')}
          </Text>
        </FxButton>
      ) : null}
      <ActionSheet
        visible={clearConfirm}
        title={t('notifications.clear_confirm', { n: String(total) })}
        cancelLabel={t('common.confirm_no')}
        onClose={() => setClearConfirm(false)}
        options={[
          {
            label: t('notifications.clear_all'),
            danger: true,
            onPress: () => void clearAll(),
          },
        ]}
      />
    </ScreenScroll>
  );
}

const styles = StyleSheet.create({
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 11,
    padding: 13,
    minHeight: 64,
  },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  unreadRow: { backgroundColor: '#F5FAFF' },
  iconBox: {
    width: 38,
    height: 38,
    borderRadius: 11,
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
  },
  main: { flex: 1 },
  title: { fontFamily: fonts.bodyBold, fontSize: 14, lineHeight: 19, color: colors.brandInk },
  body: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 17, color: colors.ink3, marginTop: 1 },
  when: { fontFamily: fonts.bodySemi, fontSize: 11.5, color: colors.ink3 },
  dot: { width: 9, height: 9, borderRadius: 5, backgroundColor: colors.brand },
  moreBtn: {
    minHeight: 43,
    paddingVertical: 9,
    paddingHorizontal: 14,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  moreText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  pressed: { backgroundColor: colors.accentSoft },
  doneRow: { flexDirection: 'row', gap: 8, marginTop: 8 },
  doneBtn: { minHeight: 36, borderRadius: 999, paddingHorizontal: 14, alignItems: 'center', justifyContent: 'center' },
  doneBtnYes: { backgroundColor: '#15803D' },
  doneBtnYesText: { fontFamily: fonts.bodyBold, fontSize: 13, color: '#fff' },
  doneBtnNo: { backgroundColor: '#FDECEC', borderWidth: 1, borderColor: '#F3C2C2' },
  doneBtnNoText: { fontFamily: fonts.bodyBold, fontSize: 13, color: '#B91C1C' },
  headRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 12 },
  headMain: { flex: 1 },
  clearBtn: {
    paddingVertical: 9,
    minHeight: 44,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 14,
    marginTop: 6,
  },
  clearText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.bad },
});
