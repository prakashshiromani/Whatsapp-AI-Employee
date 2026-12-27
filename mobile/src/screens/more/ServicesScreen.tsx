// Services & Price — web services.html hu-bahu: har row par naam,
// samay, staff chips, price (offer ho to purana kata + Offer chip),
// owner ke liye price dabane par editor (naam/price/samay, Save,
// Close) aur chalu/band switch; neeche Add service. Staff ko sirf
// price + On/Off badge (web jaisa). Shabd web i18n.py English.
import { Ionicons } from '@expo/vector-icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
} from 'react-native';

import { apiRequest } from '../../api/client';
import { useSession } from '../../auth/session';
import { ActionSheet, useActionError } from '../../components/ActionUi';
import {
  Badge,
  EmptyCard,
  ErrorCard,
  FxSlide,
  LoadingCard,
  money,
  NoteLine,
  PageTitle,
  ScreenScroll,
  SectionHead,
} from '../../components/DataUi';
import { FxButton, type FxButtonState } from '../../components/FxButton';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useToast } from '../../components/Toast';
import { useI18n } from '../../i18n';
import { colors, fonts, radius } from '../../theme';

// Backend field naam thode alag ho sakte hain — sab optional.
export interface ServiceItem {
  id: number;
  name?: string | null;
  price_inr?: number | null;
  price?: number | null;
  offer_price_inr?: number | null;
  offer_price?: number | null;
  duration_min?: number | null;
  duration_label?: string | null;
  unit_label?: string | null;
  active?: boolean | null;
  is_active?: boolean | null;
  staff_all?: boolean | null;
  staff_names?: string[] | null;
  staff_chips?: { name: string }[] | null;
  staff?: { name: string }[] | null;
}

interface ServicesData {
  items?: ServiceItem[];
  services?: ServiceItem[];
  total?: number;
}

function priceOf(s: ServiceItem): number {
  return s.price_inr ?? s.price ?? 0;
}
function offerOf(s: ServiceItem): number | null {
  const o = s.offer_price_inr ?? s.offer_price ?? null;
  return o !== null && o !== undefined && o < priceOf(s) ? o : null;
}
function isActive(s: ServiceItem): boolean {
  return s.active ?? s.is_active ?? true;
}
function staffNames(s: ServiceItem): string[] {
  if (s.staff_names?.length) return s.staff_names;
  if (s.staff_chips?.length) return s.staff_chips.map((c) => c.name);
  if (s.staff?.length) return s.staff.map((c) => c.name);
  return [];
}

export function ServicesScreen() {
  const { t } = useI18n();
  const { state } = useSession();
  // Staff login par web jaisa read-only; user abhi na aaya ho to
  // owner UI (backend asal rok lagayega, galti toast me dikhegi).
  const isOwner = !(state.status === 'signedIn' && state.user?.role === 'staff');
  const q = useQuery({
    queryKey: ['services'],
    queryFn: () => apiRequest<ServicesData>('/services'),
  });
  const items = q.data?.items ?? q.data?.services ?? [];

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()}>
      <PageTitle
        title={t('nav.services')}
        sub={
          isOwner
            ? 'Change a price and the AI replies with it at once'
            : 'Prices are shown here — only the owner can change them'
        }
      />
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? (
        <ErrorCard onRetry={() => void q.refetch()} />
      ) : null}
      {q.data && items.length === 0 ? (
        <EmptyCard big="No services yet" sub="Add the first service below." />
      ) : null}
      {items.length ? (
        <View>
          <SectionHead title={t('app.services_word')} count={items.length} />
          <View style={styles.rows}>
            {items.map((s, i) => (
              <FxSlide key={s.id} index={i}>
                <ServiceRow item={s} isOwner={isOwner} last={i === items.length - 1} />
              </FxSlide>
            ))}
          </View>
        </View>
      ) : null}
      {isOwner && q.data ? <AddService /> : null}
      <NoteLine
        icon="pricetag-outline"
        text="The AI will not accept bookings for a switched-off service. Old replies stop as soon as a price changes — no old price will ever be quoted."
      />
    </ScreenScroll>
  );
}

function PriceText({ item }: { item: ServiceItem }) {
  const price = priceOf(item);
  const offer = offerOf(item);
  if (offer !== null) {
    return (
      <View style={styles.priceCol}>
        <View style={styles.priceLine}>
          <Text style={styles.oldPrice}>{price === 0 ? 'Free' : money(price)}</Text>
          <Text style={styles.price}>{offer === 0 ? 'Free' : money(offer)}</Text>
        </View>
        <View style={styles.offerChip}>
          <Text style={styles.offerText}>
            Offer · {money(price - offer)} less
          </Text>
        </View>
      </View>
    );
  }
  return <Text style={styles.price}>{price === 0 ? 'Free' : money(price)}</Text>;
}

function ServiceRow({
  item,
  isOwner,
  last,
}: {
  item: ServiceItem;
  isOwner: boolean;
  last?: boolean;
}) {
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const active = isActive(item);
  const name = item.name ?? 'Service';
  const staff = staffNames(item);
  const [editing, setEditing] = useState(false);
  const [toggling, setToggling] = useState(false);
  const lock = useRef(false);

  async function toggle() {
    if (lock.current) return;
    lock.current = true;
    setToggling(true);
    try {
      await apiRequest(`/services/${item.id}/toggle`, { method: 'POST', body: {} });
      showToast(active ? `${name} switched off` : `${name} switched on`);
      void qc.invalidateQueries({ queryKey: ['services'] });
      void qc.invalidateQueries({ queryKey: ['home'] });
    } catch (e) {
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
      setToggling(false);
    }
  }

  return (
    <View style={[!last && styles.rowBorder, !active && styles.rowOff]}>
      <View style={styles.row}>
        <View style={styles.iconBox}>
          <Ionicons name="pricetag-outline" size={19} color={colors.accentDeep} />
        </View>
        <View style={styles.who}>
          <Text style={styles.name}>{name}</Text>
          <Text style={styles.sub}>
            {item.duration_label ??
              (item.duration_min
                ? `${item.duration_min} min`
                : (item.unit_label ?? ''))}
          </Text>
        </View>
        {isOwner ? (
          <>
            <FxButton
              variant="elastic"
              onPress={() => setEditing((v) => !v)}
              accessibilityLabel={`Change price of ${name}`}
              style={styles.priceBtn}
            >
              <PriceText item={item} />
              <Ionicons name="pencil" size={15} color={colors.brand} />
            </FxButton>
            {toggling ? (
              <ActivityIndicator color={colors.brand} style={styles.switchSpin} />
            ) : (
              <Switch
                value={active}
                onValueChange={() => void toggle()}
                trackColor={{ false: '#D4D4D8', true: colors.brand }}
                thumbColor="#fff"
                accessibilityLabel={`Switch ${name} on or off`}
              />
            )}
          </>
        ) : (
          <View style={styles.staffPrice}>
            <PriceText item={item} />
            <Badge kind={active ? 'ok' : 'cold'} label={active ? 'On' : 'Off'} />
          </View>
        )}
      </View>
      <View style={styles.staffRow}>
        <Text style={styles.staffLabel}>Who does it:</Text>
        {item.staff_all || staff.length === 0 ? (
          <View style={styles.staffChip}>
            <Text style={styles.staffChipText}>All staff can do this</Text>
          </View>
        ) : (
          staff.map((n) => (
            <View key={n} style={styles.staffChip}>
              <Text style={styles.staffChipText}>{n}</Text>
            </View>
          ))
        )}
      </View>
      {isOwner && editing ? (
        <ServiceEditor item={item} onClose={() => setEditing(false)} />
      ) : null}
    </View>
  );
}

function useServiceForm(initial: { name: string; price: string; duration: string }) {
  const [name, setName] = useState(initial.name);
  const [price, setPrice] = useState(initial.price);
  const [duration, setDuration] = useState(initial.duration);
  const priceNum = Number(price);
  const durationNum = Number(duration);
  const valid =
    name.trim().length > 0 &&
    price.trim() !== '' &&
    Number.isFinite(priceNum) &&
    priceNum >= 0 &&
    Number.isFinite(durationNum) &&
    durationNum >= 5 &&
    durationNum <= 600;
  return { name, setName, price, setPrice, duration, setDuration, priceNum, durationNum, valid };
}

function FormFields({
  form,
  nameLabel,
}: {
  form: ReturnType<typeof useServiceForm>;
  nameLabel: string;
}) {
  return (
    <>
      <Text style={styles.fieldLabel}>{nameLabel}</Text>
      <TextInput
        value={form.name}
        onChangeText={form.setName}
        maxLength={80}
        accessibilityLabel={nameLabel}
        style={styles.input}
      />
      <View style={styles.edRow}>
        <View style={styles.edCol}>
          <Text style={styles.fieldLabel}>Price (₹)</Text>
          <TextInput
            value={form.price}
            onChangeText={(v) => form.setPrice(v.replace(/[^0-9]/g, ''))}
            keyboardType="number-pad"
            accessibilityLabel="Price (₹)"
            style={styles.input}
          />
        </View>
        <View style={styles.edCol}>
          <Text style={styles.fieldLabel}>Duration (minutes)</Text>
          <TextInput
            value={form.duration}
            onChangeText={(v) => form.setDuration(v.replace(/[^0-9]/g, ''))}
            keyboardType="number-pad"
            accessibilityLabel="Duration (minutes)"
            style={styles.input}
          />
        </View>
      </View>
    </>
  );
}

function ServiceEditor({ item, onClose }: { item: ServiceItem; onClose: () => void }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const form = useServiceForm({
    name: item.name ?? '',
    price: String(priceOf(item)),
    duration: String(item.duration_min ?? 30),
  });
  const [saveState, setSaveState] = useState<FxButtonState>('idle');
  const [confirmFree, setConfirmFree] = useState(false);
  const lock = useRef(false);
  const busy = saveState !== 'idle';

  async function save() {
    if (!form.valid || lock.current) return;
    lock.current = true;
    setSaveState('busy');
    try {
      await apiRequest(`/services/${item.id}/update`, {
        method: 'POST',
        body: {
          name: form.name.trim(),
          price_inr: Math.round(form.priceNum),
          duration_min: Math.round(form.durationNum),
        },
      });
      setSaveState('success');
      showToast('New price is live', 'success');
      void qc.invalidateQueries({ queryKey: ['services'] });
      void qc.invalidateQueries({ queryKey: ['home'] });
      setTimeout(onClose, 900);
    } catch (e) {
      setSaveState('idle');
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
    }
  }


  return (
    <View style={styles.editor}>
      <FormFields form={form} nameLabel="Service name" />
      <View style={styles.edRow}>
        <FxButton
          variant="confirm"
          state={saveState}
          disabled={!form.valid}
          onPress={() =>
            form.priceNum === 0 && priceOf(item) > 0
              ? setConfirmFree(true)
              : void save()
          }
          accessibilityLabel="Save"
          outerStyle={styles.saveOuter}
          style={styles.primaryBtn}
          background={
            <Gradient
              colors={form.valid ? GRADIENTS.primary : ['#B9CBDC', '#9FB6CC']}
              style={styles.btnBg}
            />
          }
          busyContent={
            <>
              <ActivityIndicator size="small" color="#fff" />
              <Text style={styles.primaryText}>Save</Text>
            </>
          }
          successContent={
            <>
              <Ionicons name="checkmark-circle" size={20} color="#15803D" />
              <Text style={styles.successText}>Saved</Text>
            </>
          }
        >
          <Text style={styles.primaryText}>Save</Text>
        </FxButton>
        <Pressable
          onPress={onClose}
          disabled={busy}
          accessibilityRole="button"
          accessibilityLabel={t('common.close')}
          style={({ pressed }) => [styles.ghostBtn, pressed && styles.pressed]}
        >
          <Text style={styles.ghostText}>{t('common.close')}</Text>
        </Pressable>
      </View>
      <Text style={styles.noteText}>
        Time: {form.duration || '—'} min · The AI uses the new price as soon as
        you save.
      </Text>
      <Text style={styles.noteText}>
        Existing bookings keep their price — the new price applies to new
        bookings
      </Text>
      {form.valid ? (
        <Text style={styles.aiSay}>
          AI will now say: {form.name.trim()} ₹{Math.round(form.priceNum)}
        </Text>
      ) : null}

      <ActionSheet
        visible={confirmFree}
        title="Make it free?"
        message="The AI will tell customers “Free”."
        cancelLabel={t('common.confirm_no')}
        onClose={() => setConfirmFree(false)}
        options={[
          {
            label: t('common.confirm_yes'),
            icon: 'pricetag-outline',
            onPress: () => void save(),
          },
        ]}
      />
    </View>
  );
}

function AddService() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [open, setOpen] = useState(false);
  const form = useServiceForm({ name: '', price: '', duration: '30' });
  const [addState, setAddState] = useState<FxButtonState>('idle');
  const lock = useRef(false);

  async function add() {
    if (!form.valid || lock.current) return;
    lock.current = true;
    setAddState('busy');
    try {
      await apiRequest('/services', {
        method: 'POST',
        body: {
          name: form.name.trim(),
          price_inr: Math.round(form.priceNum),
          duration_min: Math.round(form.durationNum),
        },
      });
      setAddState('success');
      showToast(`${form.name.trim()} added`, 'success');
      void qc.invalidateQueries({ queryKey: ['services'] });
      void qc.invalidateQueries({ queryKey: ['home'] });
      setTimeout(() => {
        setAddState('idle');
        setOpen(false);
        form.setName('');
        form.setPrice('');
        form.setDuration('30');
      }, 900);
    } catch (e) {
      setAddState('idle');
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
    }
  }

  if (!open) {
    return (
      <FxButton
        variant="tap"
        onPress={() => setOpen(true)}
        accessibilityLabel="Add service"
        style={styles.addRow}
      >
        <Ionicons name="add" size={20} color={colors.brandDeep} />
        <Text style={styles.addText}>Add service</Text>
      </FxButton>
    );
  }

  return (
    <View style={styles.addCard}>
      <FormFields form={form} nameLabel="Service name" />
      <View style={styles.edRow}>
        <FxButton
          variant="morph"
          state={addState}
          disabled={!form.valid}
          onPress={() => void add()}
          accessibilityLabel="Add service"
          outerStyle={styles.saveOuter}
          style={styles.primaryBtn}
          background={
            <Gradient
              colors={form.valid ? GRADIENTS.primary : ['#B9CBDC', '#9FB6CC']}
              style={styles.btnBg}
            />
          }
          busyContent={
            <>
              <ActivityIndicator size="small" color="#fff" />
              <Text style={styles.primaryText}>Add service</Text>
            </>
          }
          successContent={
            <>
              <Ionicons name="checkmark-circle" size={20} color="#15803D" />
              <Text style={styles.successText}>Added</Text>
            </>
          }
        >
          <Ionicons name="add" size={18} color="#fff" />
          <Text style={styles.primaryText}>Add service</Text>
        </FxButton>
        <Pressable
          onPress={() => setOpen(false)}
          disabled={addState !== 'idle'}
          accessibilityRole="button"
          accessibilityLabel={t('common.close')}
          style={({ pressed }) => [styles.ghostBtn, pressed && styles.pressed]}
        >
          <Text style={styles.ghostText}>{t('common.close')}</Text>
        </Pressable>
      </View>
    </View>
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
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  rowOff: { opacity: 0.55 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 11, padding: 14, paddingBottom: 8 },
  iconBox: {
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  who: { flex: 1 },
  name: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: colors.brandInk },
  sub: { fontFamily: fonts.body, fontSize: 12.5, color: '#45698C', marginTop: 1 },
  priceBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    minHeight: 44,
    paddingHorizontal: 8,
    borderRadius: 12,
  },
  priceCol: { alignItems: 'flex-end', gap: 3 },
  priceLine: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  price: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk },
  oldPrice: {
    fontFamily: fonts.bodySemi,
    fontSize: 13.5,
    color: '#45698C',
    textDecorationLine: 'line-through',
  },
  offerChip: {
    backgroundColor: '#FEF3D8',
    borderRadius: 999,
    paddingVertical: 2,
    paddingHorizontal: 8,
  },
  offerText: { fontFamily: fonts.bodyBold, fontSize: 11, color: '#B45309' },
  switchSpin: { width: 51 },
  staffPrice: { alignItems: 'flex-end', gap: 4 },
  staffRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 14,
    paddingBottom: 12,
    paddingLeft: 65,
  },
  staffLabel: { fontFamily: fonts.bodySemi, fontSize: 12, color: colors.muted },
  staffChip: {
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 999,
    paddingVertical: 2,
    paddingHorizontal: 9,
  },
  staffChipText: { fontFamily: fonts.bodySemi, fontSize: 12, color: colors.brandInk },
  editor: {
    borderTopWidth: 1,
    borderTopColor: colors.line,
    backgroundColor: colors.bg,
    padding: 14,
    gap: 8,
  },
  addCard: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    padding: 14,
    gap: 8,
  },
  fieldLabel: { fontFamily: fonts.bodyBold, fontSize: 13, color: colors.brandInk },
  input: {
    minHeight: 48,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    backgroundColor: '#fff',
    paddingHorizontal: 12,
    fontFamily: fonts.body,
    fontSize: 15,
    color: colors.ink2,
  },
  edRow: { flexDirection: 'row', gap: 10, marginTop: 2 },
  edCol: { flex: 1, gap: 6 },
  saveOuter: {
    flex: 1,
    borderRadius: 14,
    shadowColor: colors.brand,
    shadowOpacity: 0.25,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
  },
  primaryBtn: {
    minHeight: 50,
    borderRadius: 14,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    overflow: 'hidden',
  },
  btnBg: { position: 'absolute', left: 0, right: 0, top: 0, bottom: 0 },
  primaryText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
  successText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#15803D' },
  ghostBtn: {
    minHeight: 50,
    paddingHorizontal: 20,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
  },
  ghostText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#45698C' },
  pressed: { backgroundColor: colors.accentSoft },
  noteText: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 18, color: '#45698C' },
  aiSay: { fontFamily: fonts.bodySemi, fontSize: 13, color: '#15803D' },
  deleteBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    minHeight: 44,
    alignSelf: 'flex-start',
    paddingHorizontal: 4,
  },
  deleteText: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: '#DC2626' },
  addRow: {
    minHeight: 54,
    borderRadius: radius.card,
    borderWidth: 1.5,
    borderStyle: 'dashed',
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    overflow: 'hidden',
  },
  addText: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandDeep },
});
