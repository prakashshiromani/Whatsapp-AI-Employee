// Approvals — web approvals.html jaisa card: naam, WhatsApp line,
// title, customer ke shabd, price purana -> naya, expiry.
// Approve/Reject Step 4 write hai — fake button nahi, note line.
import { Ionicons } from '@expo/vector-icons';
import { useQuery } from '@tanstack/react-query';
import { StyleSheet, Text, View } from 'react-native';

import { api, type ApprovalItem } from '../api/client';
import { queryKeys } from '../cache/queryClient';
import {
  EmptyCard,
  ErrorCard,
  FxSlide,
  Ini,
  LoadingCard,
  money,
  NoteLine,
  PageTitle,
  relTime,
  ScreenScroll,
} from '../components/DataUi';
import { useI18n } from '../i18n';
import { colors, fonts, radius } from '../theme';

export function ApprovalsScreen() {
  const { t } = useI18n();
  const q = useQuery({ queryKey: queryKeys.approvals, queryFn: api.approvals });
  const items = q.data?.items ?? [];

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()}>
      <PageTitle title={t('nav.approvals')} sub={t('approvals.subtitle')} />
      {q.data ? (
        <Text style={styles.pendingLine}>
          {q.data.total} {t('approvals.pending_word')}
        </Text>
      ) : null}
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}
      {q.data && items.length === 0 ? (
        <EmptyCard big={t('approvals.empty')} sub={t('approvals.empty_sub')} />
      ) : null}
      {items.map((a, i) => (
        <FxSlide key={a.id} index={i}>
          <ApprovalCard item={a} />
        </FxSlide>
      ))}
      {items.length ? <NoteLine text={t('app.approve_next_step')} /> : null}
      <NoteLine icon="shield-checkmark-outline" text={t('approvals.note')} />
    </ScreenScroll>
  );
}

function ApprovalCard({ item }: { item: ApprovalItem }) {
  const { t } = useI18n();
  const title = item.service_name
    ? item.discount_inr
      ? `${item.customer_name} · ${item.service_name} · ${money(item.discount_inr)} off`
      : `${item.customer_name} · ${item.service_name}`
    : item.customer_name;
  return (
    <View style={styles.card}>
      <View style={styles.top}>
        <Ini name={item.customer_name} />
        <View style={styles.who}>
          <Text style={styles.name}>{item.customer_name}</Text>
          <Text style={styles.sub}>
            {t('approvals.whatsapp_line', { when: relTime(item.created_at, t) })}
          </Text>
        </View>
        {item.type ? (
          <View style={styles.tag}>
            <Text style={styles.tagText}>{item.type}</Text>
          </View>
        ) : null}
      </View>
      <Text style={styles.title}>{title}</Text>
      {item.customer_message ? (
        <View style={styles.evidence}>
          <Text style={styles.evidenceLabel}>{t('approvals.customer_wrote')}</Text>
          <Text style={styles.quote}>“{item.customer_message}”</Text>
        </View>
      ) : null}
      {item.list_price_inr !== null && item.final_price_inr !== null ? (
        <>
          <View style={styles.priceRow}>
            <Text style={styles.oldPrice}>{money(item.list_price_inr)}</Text>
            <Ionicons name="arrow-forward" size={18} color={colors.muted} />
            <Text style={styles.newPrice}>{money(item.final_price_inr)}</Text>
            {item.discount_inr ? (
              <View style={styles.save}>
                <Text style={styles.saveText}>{money(item.discount_inr)} off</Text>
              </View>
            ) : null}
          </View>
          <Text style={styles.youGet}>
            {t('approvals.you_get', {
              amt: String(item.final_price_inr),
              less: String(item.discount_inr ?? 0),
            })}
          </Text>
        </>
      ) : null}
      {item.expires_at ? (
        <View style={styles.expiry}>
          <Ionicons name="time-outline" size={16} color="#B45309" />
          <Text style={styles.expiryText}>
            {t('app.expires_in', {
              when: new Date(item.expires_at).toLocaleString('en-IN', {
                day: 'numeric',
                month: 'short',
                hour: 'numeric',
                minute: '2-digit',
              }),
            })}
          </Text>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  pendingLine: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#B45309' },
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
  name: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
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
  priceRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  oldPrice: {
    fontFamily: fonts.bodySemi,
    fontSize: 16,
    color: '#45698C',
    textDecorationLine: 'line-through',
  },
  newPrice: { fontFamily: fonts.bodyBold, fontSize: 22, color: colors.brandInk },
  save: { backgroundColor: '#E7F6EC', borderRadius: 999, paddingVertical: 4, paddingHorizontal: 10 },
  saveText: { fontFamily: fonts.bodyBold, fontSize: 12, color: '#15803D' },
  youGet: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: '#15803D' },
  expiry: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  expiryText: { fontFamily: fonts.bodySemi, fontSize: 13, color: '#B45309' },
});
