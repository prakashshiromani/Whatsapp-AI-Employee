// Approvals — web approvals.html jaisa poora: pending card par
// Approve/Reject asal backend se, high-discount par chetaavni +
// tick, injection par matlab wali line, khaali haalat me discount
// limit wala Settings button, neeche Decided section asal data se,
// pending line web jaisi saada grey.
import { Ionicons } from '@expo/vector-icons';
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import {
  api,
  type ApprovalItem,
  type DecidedApproval,
} from '../api/client';
import { useSession } from '../auth/session';
import { queryKeys } from '../cache/queryClient';
import {
  displayName,
  refreshAfterAction,
  useActionError,
} from '../components/ActionUi';
import {
  Badge,
  EmptyCard,
  ErrorCard,
  FxSlide,
  Ini,
  LoadingCard,
  LoadMoreButton,
  money,
  dateInTz,
  NoteLine,
  PageTitle,
  relTime,
  ScreenScroll,
  SectionHead,
} from '../components/DataUi';
import { FxButton, type FxButtonState } from '../components/FxButton';
import { Gradient } from '../components/Gradient';
import { useToast } from '../components/Toast';
import { useI18n } from '../i18n';
import { dedupeById } from '../listHelpers';
import { colors, fonts, radius } from '../theme';

export function ApprovalsScreen({
  onOpenSettings,
}: {
  onOpenSettings: () => void;
}) {
  const { t } = useI18n();
  const { state } = useSession();
  const isOwner = state.status === 'signedIn' && state.role === 'owner';
  const q = useInfiniteQuery({
    queryKey: queryKeys.approvals,
    queryFn: ({ pageParam }) => api.approvals(50, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) =>
      last?.has_more ? (last.offset ?? 0) + (last.items?.length ?? 0) : undefined,
  });
  const pages = q.data?.pages ?? [];
  // Audit3-D: offset pagination me wahi id do page me aa sakta
  // tha — duplicate key warning ki jad yahi thi.
  const items = dedupeById(pages.flatMap((pg) => pg.items ?? []));
  const decided = dedupeById(pages[0]?.decided ?? []);
  const total = pages[0]?.total;

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle
        title={t('nav.approvals')}
        sub={isOwner ? t('approvals.subtitle') : t('team.approvals_sub')}
      />
      {q.data ? (
        <Text style={styles.pendingLine}>
          {total ?? '—'} {t('approvals.pending_word')}
        </Text>
      ) : null}
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {q.data && items.length === 0 ? (
        <View style={styles.emptyWrap}>
          <EmptyCard
            big={t('approvals.empty')}
            sub={isOwner ? t('approvals.empty_sub') : t('team.approvals_empty_sub')}
          />
          {isOwner ? (
          <Pressable
            onPress={onOpenSettings}
            hitSlop={6}
            accessibilityRole="button"
            accessibilityLabel={t('approvals.limit_link')}
            style={({ pressed }) => [styles.limitBtn, pressed && styles.pressed]}
          >
            <Text style={styles.limitText}>{t('approvals.limit_link')} ›</Text>
          </Pressable>
          ) : null}
        </View>
      ) : null}
      {items.map((a, i) => (
        <FxSlide key={`approval-${a.id}`} index={i}>
          <ApprovalCard item={a} canDecide={isOwner} />
        </FxSlide>
      ))}
      {decided.length ? (
        <View>
          <SectionHead title={t('approvals.decided')} />
          <View style={styles.rows}>
            {decided.map((d, i) => (
              <DecidedRow key={`decided-${d.id}`} item={d} last={i === decided.length - 1} />
            ))}
          </View>
        </View>
      ) : null}
      <LoadMoreButton
        hasMore={!!q.hasNextPage}
        busy={q.isFetchingNextPage}
        onPress={() => void q.fetchNextPage()}
      />
      <NoteLine
        icon="shield-checkmark-outline"
        text={isOwner ? t('approvals.note') : t('team.approvals_note')}
      />
    </ScreenScroll>
  );
}

function DecidedRow({ item, last }: { item: DecidedApproval; last?: boolean }) {
  const { t } = useI18n();
  const label = item.is_injection
    ? t('approvals.injection_tag')
    : item.discount_inr !== null
      ? `${t('app.discount_word')} ${money(item.discount_inr)} — ${item.service_name ?? ''}`
      : `${t('app.discount_word')} — ${item.service_name ?? ''}`;
  const priceLine =
    item.list_price_inr !== null &&
    item.final_price_inr !== null &&
    item.discount_inr !== null
      ? t('approvals.decided_price_line', {
          service: item.service_name ?? '',
          list: item.list_price_inr.toLocaleString('en-IN'),
          amt: item.final_price_inr.toLocaleString('en-IN'),
          less: item.discount_inr.toLocaleString('en-IN'),
        })
      : null;
  const kind =
    item.status === 'approved'
      ? 'ok'
      : item.status === 'withdrawn'
        ? 'cold'
        : 'bad';
  return (
    <View style={[styles.decidedRow, !last && styles.rowBorder]}>
      <Ini name={item.customer_name} />
      <View style={styles.who}>
        <Text style={styles.name}>{displayName(item.customer_name)}</Text>
        <Text style={styles.sub}>
          {label} · {relTime(item.decided_at ?? item.created_at, t)}
        </Text>
        {priceLine ? <Text style={styles.sub}>{priceLine}</Text> : null}
        <View style={styles.decidedBadge}>
          <Badge
            kind={kind}
            label={
              ['approved', 'rejected', 'expired', 'withdrawn'].includes(item.status)
                ? t(`status.${item.status}`)
                : t('audit.unknown')
            }
          />
        </View>
      </View>
    </View>
  );
}

function ApprovalCard({
  item,
  canDecide,
}: {
  item: ApprovalItem;
  canDecide: boolean;
}) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [approveState, setApproveState] = useState<FxButtonState>('idle');
  const [rejectState, setRejectState] = useState<FxButtonState>('idle');
  const busy = approveState !== 'idle' || rejectState !== 'idle';
  const expired =
    item.status === 'expired' ||
    (!!item.expires_at && new Date(item.expires_at).getTime() <= Date.now());
  const [tick, setTick] = useState(false);
  const high = !!item.high_discount;
  const injection = !!item.is_injection;
  const name = displayName(item.customer_name);
  const first = name.split(' ')[0] || name;
  const isDiscount = item.type === 'discount';
  const isRefund = (item.type ?? '').toLowerCase().includes('refund');
  const tagLabel = isDiscount
    ? t('app.discount_word')
    : injection
      ? t('approvals.injection_tag')
      : isRefund
        ? 'Refund'
        : t('nav.approvals');
  const title =
    isDiscount && item.pct_off !== null && item.pct_off !== undefined
      ? t('approvals.discount_title_pct', {
          name: first,
          service: item.service_name ?? '',
          pct: String(item.pct_off),
        })
      : isDiscount && item.discount_inr
        ? t('approvals.discount_title_amt', {
            name: first,
            service: item.service_name ?? '',
            amt: String(item.discount_inr),
          })
        : isRefund && item.amount_inr
          ? t('approvals.refund_title', {
              name: first,
              amt: String(item.amount_inr),
            })
          : injection
            ? t('approvals.injection_title', { name: first })
            : name;
  const detail = isDiscount
    ? t('approvals.discount_body', { name: first }) +
      (item.starts_at ? ` · ${dateInTz(item.starts_at)}` : '') +
      (item.superseded_from
        ? ` · ₹${item.superseded_from}`
        : '')
    : injection
      ? t('approvals.injection_body', { name: first }) +
        (item.attempts && item.attempts > 1
          ? ` · ${item.attempts}`
          : '')
      : (item.detail ?? '');
  const history =
    item.visit_count === undefined
      ? null
      : item.visit_count > 0
        ? t('approvals.history_visits', { n: String(item.visit_count) }) +
          (item.last_visit_at
            ? t('approvals.history_last', {
                when: dateInTz(item.last_visit_at),
              })
            : '')
        : t('approvals.history_first');

  async function decide(decision: 'approved' | 'rejected') {
    if (!canDecide || busy || expired) return;
    const setState = decision === 'approved' ? setApproveState : setRejectState;
    setState('busy');
    try {
      const res = await api.approvalDecide(item.id, decision, tick);
      setState('success');
      const msg = res.customer_message_sent
        ? t(decision === 'approved' ? 'app.approved_sent' : 'app.rejected_sent')
        : res.note && /window/i.test(res.note)
          ? t('app.decided_window')
          : t('app.decided_saved');
      showToast(msg, 'approval');
      setTimeout(() => setState('idle'), 1600);
    } catch (e) {
      setState('idle');
      showToast(actionError(e), 'error');
    }
    refreshAfterAction(qc);
  }

  return (
    <View style={styles.card}>
      <View style={styles.top}>
        <Ini name={item.customer_name} />
        <View style={styles.who}>
          <Text style={styles.name}>{name}</Text>
          <Text style={styles.sub}>
            {t('approvals.whatsapp_line', { when: relTime(item.created_at, t) })}
            {history ? ` · ${history}` : ''}
          </Text>
        </View>
        <View style={styles.tag}>
          <Text style={styles.tagText}>{tagLabel}</Text>
        </View>
      </View>
      <Text style={styles.title}>{title}</Text>
      {detail ? <Text style={styles.detailText}>{detail}</Text> : null}
      {item.customer_message && (isDiscount || injection) ? (
        <View style={styles.evidence}>
          <Text style={styles.evidenceLabel}>{t('approvals.customer_wrote')}</Text>
          <Text style={styles.quote}>“{item.customer_message}”</Text>
        </View>
      ) : null}
      {injection && canDecide ? (
        <Text style={styles.injectionMeaning}>
          {t('approvals.injection_meaning')}
        </Text>
      ) : null}
      {item.list_price_inr !== null && item.final_price_inr !== null ? (
        <>
          <View style={styles.priceRow}>
            <Text style={styles.oldPrice}>{money(item.list_price_inr)}</Text>
            <Ionicons name="arrow-forward" size={18} color={colors.muted} />
            <Text style={styles.newPrice}>{money(item.final_price_inr)}</Text>
            {item.discount_inr ? (
              <View style={styles.save}>
                <Text style={styles.saveText}>
                  {t('approvals.save_kam', {
                    amt: item.discount_inr.toLocaleString('en-IN'),
                  })}
                </Text>
              </View>
            ) : null}
          </View>
          <View style={styles.breakdown}>
            <View style={styles.breakCol}>
              <Text style={styles.breakLabel}>{t('approvals.old_price')}</Text>
              <Text style={styles.breakValue}>{money(item.list_price_inr)}</Text>
            </View>
            <View style={styles.breakCol}>
              <Text style={styles.breakLabel}>{t('app.discount_word')}</Text>
              <Text style={styles.breakValue}>
                −{money(item.discount_inr)}
              </Text>
            </View>
            <View style={styles.breakCol}>
              <Text style={styles.breakLabel}>{t('approvals.new_price')}</Text>
              <Text style={styles.breakValue}>{money(item.final_price_inr)}</Text>
            </View>
          </View>
          {item.discount_inr ? (
            <Text style={styles.youGet}>
              {t('approvals.you_get', {
                amt: String(item.final_price_inr),
                less: String(item.discount_inr),
              })}
              {' · '}
              {item.limit_over && item.limit_percent !== undefined
                ? t('approvals.limit_over', {
                    limit: String(item.limit_percent),
                    over: String(item.limit_over),
                  })
                : item.limit_percent !== undefined
                  ? t('approvals.limit_within')
                  : ''}
            </Text>
          ) : null}
        </>
      ) : null}
      {high ? (
        <>
          <Text style={styles.highWarn}>
            {item.pct_off !== null && item.pct_off !== undefined
              ? t('approvals.high_discount_warn', { pct: String(item.pct_off) })
              : t('approvals.high_discount_confirm')}
          </Text>
          {canDecide ? (
          <Pressable
            onPress={() => setTick((v) => !v)}
            hitSlop={6}
            accessibilityRole="checkbox"
            accessibilityState={{ checked: tick }}
            accessibilityLabel={t('approvals.high_discount_confirm')}
            style={styles.tickRow}
          >
            <View style={[styles.checkbox, tick && styles.checkboxOn]}>
              {tick ? <Ionicons name="checkmark" size={16} color="#fff" /> : null}
            </View>
            <Text style={styles.tickText}>
              {t('approvals.high_discount_confirm')}
            </Text>
          </Pressable>
          ) : null}
        </>
      ) : null}
      <View style={styles.expiry}>
        <Ionicons name="time-outline" size={16} color="#B45309" />
        <Text style={styles.expiryText}>{expiryText(item.expires_at, t)}</Text>
      </View>
      {canDecide ? (
      <View style={styles.actionRow}>
        <FxButton
          variant="morph"
          state={approveState}
          disabled={expired || (high && !tick) || rejectState !== 'idle'}
          onPress={() => void decide('approved')}
          accessibilityLabel={t('approvals.approve')}
          outerStyle={styles.approveOuter}
          style={styles.approveBtn}
          background={
            <Gradient
              colors={
                high && !tick
                  ? ['#B9CFC2', '#9DB8A6']
                  : ['#3ECF8E', '#17A34A']
              }
              style={styles.btnGradient}
            />
          }
          busyContent={
            <>
              <ActivityIndicator size="small" color="#fff" />
              <Text style={styles.approveText}>{t('approvals.approve')}</Text>
            </>
          }
          successContent={
            <>
              <Ionicons name="checkmark-circle" size={21} color="#15803D" />
              <Text style={styles.approveSuccessText}>
                {t('approvals.approve')}
              </Text>
            </>
          }
        >
          <View style={styles.approveIcon}>
            <Ionicons name="checkmark" size={17} color="#fff" />
          </View>
          <Text style={styles.approveText}>{t('approvals.approve')}</Text>
        </FxButton>
        <FxButton
          variant="reject"
          rippleColor="rgba(220,38,38,0.16)"
          successColor="#FDECEC"
          state={rejectState}
          disabled={expired || approveState !== 'idle'}
          onPress={() => void decide('rejected')}
          accessibilityLabel={t('approvals.reject')}
          outerStyle={styles.rejectOuter}
          style={styles.rejectBtn}
          busyContent={
            <>
              <ActivityIndicator size="small" color="#DC2626" />
              <Text style={styles.rejectText}>{t('approvals.reject')}</Text>
            </>
          }
          successContent={
            <>
              <Ionicons name="close-circle" size={21} color="#DC2626" />
              <Text style={styles.rejectText}>{t('approvals.reject')}</Text>
            </>
          }
        >
          <Ionicons name="close" size={19} color="#DC2626" />
          <Text style={styles.rejectText}>{t('approvals.reject')}</Text>
        </FxButton>
      </View>
      ) : (
        <NoteLine icon="lock-closed-outline" text={t('team.owner_decides')} />
      )}
    </View>
  );
}

function expiryText(
  iso: string | null,
  t: (key: string, vars?: Record<string, string>) => string,
): string {
  if (!iso) return t('audit.unknown');
  const ms = new Date(iso).getTime() - Date.now();
  if (!Number.isFinite(ms)) return t('audit.unknown');
  if (ms <= 0) return t('audit.expired');
  const mins = Math.round(ms / 60000);
  const when =
    mins < 60
      ? `${mins} min`
      : mins < 1440
        ? `${Math.round(mins / 60)} hr`
        : `${Math.round(mins / 1440)} d`;
  return t('app.expires_in_rel', { when });
}

const styles = StyleSheet.create({
  pendingLine: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#45698C' },
  emptyWrap: { gap: 12, alignItems: 'center' },
  limitBtn: {
    minHeight: 43,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 13,
    paddingVertical: 9,
  },
  limitText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
  pressed: { backgroundColor: colors.accentSoft },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  decidedRow: {
    flexDirection: 'row',
    gap: 11,
    padding: 14,
    alignItems: 'flex-start',
  },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  decidedBadge: { flexDirection: 'row', marginTop: 7 },
  card: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 16,
    gap: 11,
  },
  top: { flexDirection: 'row', alignItems: 'center', gap: 11 },
  who: { flex: 1 },
  name: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  sub: { fontFamily: fonts.body, fontSize: 12.5, color: '#45698C', marginTop: 1 },
  tag: {
    backgroundColor: '#FEF3D8',
    borderRadius: 999,
    paddingVertical: 5,
    paddingHorizontal: 10,
  },
  tagText: {
    fontFamily: fonts.bodyBold,
    fontSize: 11,
    letterSpacing: 0.7,
    textTransform: 'uppercase',
    color: '#B45309',
  },
  title: { fontFamily: fonts.bodyBold, fontSize: 17, lineHeight: 23, color: colors.brandInk },
  evidence: {
    backgroundColor: colors.bg,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    padding: 12,
    gap: 4,
  },
  evidenceLabel: {
    fontFamily: fonts.bodyBold,
    fontSize: 11,
    letterSpacing: 0.6,
    textTransform: 'uppercase',
    color: '#45698C',
  },
  quote: { fontFamily: fonts.body, fontSize: 14.5, lineHeight: 21, color: colors.ink2 },
  injectionMeaning: {
    fontFamily: fonts.bodySemi,
    fontSize: 13.5,
    lineHeight: 19,
    color: '#92400E',
    backgroundColor: '#FEF3D8',
    borderRadius: 12,
    padding: 12,
    overflow: 'hidden',
  },
  priceRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  oldPrice: {
    fontFamily: fonts.bodySemi,
    fontSize: 16,
    color: '#45698C',
    textDecorationLine: 'line-through',
  },
  newPrice: { fontFamily: fonts.bodyBold, fontSize: 22, color: colors.brandInk },
  save: { backgroundColor: '#FEF3D8', borderRadius: 999, paddingVertical: 4, paddingHorizontal: 10 },
  saveText: { fontFamily: fonts.bodyBold, fontSize: 12, color: '#B45309' },
  youGet: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#15803D' },
  highWarn: {
    fontFamily: fonts.bodyBold,
    fontSize: 13.5,
    lineHeight: 19,
    color: '#7F1D1D',
  },
  tickRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    minHeight: 44,
    backgroundColor: '#FDECEC',
    borderWidth: 1,
    borderColor: '#F3C2C2',
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 9,
  },
  checkbox: {
    width: 24,
    height: 24,
    borderRadius: 7,
    borderWidth: 2,
    borderColor: '#DC2626',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: '#fff',
  },
  checkboxOn: { backgroundColor: '#DC2626' },
  tickText: {
    flex: 1,
    fontFamily: fonts.bodyBold,
    fontSize: 13.5,
    lineHeight: 18,
    color: '#7F1D1D',
  },
  detailText: {
    fontFamily: fonts.body,
    fontSize: 13.5,
    lineHeight: 19,
    color: '#45698C',
  },
  breakdown: {
    flexDirection: 'row',
    gap: 10,
    backgroundColor: colors.bg,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    padding: 12,
  },
  breakCol: { flex: 1, gap: 2 },
  breakLabel: {
    fontFamily: fonts.bodySemi,
    fontSize: 11,
    letterSpacing: 0.5,
    textTransform: 'uppercase',
    color: '#45698C',
  },
  breakValue: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  expiry: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  expiryText: { fontFamily: fonts.bodySemi, fontSize: 13, color: '#B45309' },
  actionRow: { flexDirection: 'row', gap: 8, marginTop: 2 },
  approveOuter: {
    flex: 1.25,
    borderRadius: 14,
    shadowColor: '#17A34A',
    shadowOpacity: 0.28,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 5 },
    elevation: 4,
  },
  approveBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 12,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
    gap: 8,
    overflow: 'hidden',
  },
  btnGradient: {
    position: 'absolute',
    left: 0,
    right: 0,
    top: 0,
    bottom: 0,
  },
  approveIcon: {
    width: 26,
    height: 26,
    borderRadius: 13,
    backgroundColor: 'rgba(255,255,255,0.24)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  approveText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#fff' },
  approveSuccessText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#15803D' },
  rejectOuter: { flex: 1, borderRadius: 14 },
  rejectBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 12,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
    gap: 7,
    backgroundColor: '#fff',
    borderWidth: 1.5,
    borderColor: '#F3C2C2',
    overflow: 'hidden',
  },
  rejectText: { fontFamily: fonts.bodyBold, fontSize: 16, color: '#DC2626' },
});
