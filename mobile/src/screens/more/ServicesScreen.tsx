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
  Text,
  TextInput,
  View,
} from 'react-native';

import { ApiError, apiRequest } from '../../api/client';
import { useSession } from '../../auth/session';
import { useActionError } from '../../components/ActionUi';
import { ConfirmPopup } from '../../components/ConfirmPopup';
import {
  Badge,
  EmptyCard,
  ErrorCard,
  FxSlide,
  LoadingCard,
  money,
  PageTitle,
  ScreenScroll,
} from '../../components/DataUi';
import { FxButton, type FxButtonState } from '../../components/FxButton';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useToast } from '../../components/Toast';
import { categoryWords, normBizType, useI18n } from '../../i18n';
import { colors, fonts, radius } from '../../theme';

// Backend field naam thode alag ho sakte hain — sab optional.
export interface ServiceItem {
  id: number;
  name?: string | null;
  // Backend price string bhejta hai ("300.00") — number bhi chalega.
  price_inr?: number | string | null;
  price?: number | string | null;
  offer_price_inr?: number | string | null;
  offer_price?: number | string | null;
  duration_min?: number | null;
  duration_label?: string | null;
  unit_label?: string | null;
  active?: boolean | null;
  is_active?: boolean | null;
  staff_all?: boolean | null;
  staff_names?: string[] | null;
  staff_chips?: { name: string }[] | null;
  staff?: { name: string }[] | null;
  sic_class?: string | null;
}

interface ServicesData {
  items?: ServiceItem[];
  services?: ServiceItem[];
  total?: number;
  business_type?: string;
}

function numOf(v: number | string | null | undefined): number | null {
  // Backend Decimal ko string ("300.00") bhejta hai; string ko
  // Number.isFinite reject kar deta tha, isliye dash dikhta tha.
  if (v === null || v === undefined || v === '') return null;
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}
function priceOf(s: ServiceItem): number | null {
  // Price na aaye to jhootha Free/₹0 nahi (audit medium).
  return numOf(s.price_inr ?? s.price);
}
function offerOf(s: ServiceItem): number | null {
  const o = numOf(s.offer_price_inr ?? s.offer_price);
  const price = priceOf(s);
  return o !== null && o !== undefined && price !== null && o < price ? o : null;
}
function isActive(s: ServiceItem): boolean {
  return s.active ?? s.is_active ?? true;
}
// Web dashboard.py _SERVICE_ICON_KEYWORDS + _SIC_CLASSES hu-bahu:
// icon service ke naam ke shabd se, rang list ke number se ghumta hai
// (sky -> azure -> teal -> amber). Backend sic_class bhejta hai;
// na aaye to wahi cycle yahan se.
const SIC: Record<string, { bg: string; fg: string }> = {
  sky: { bg: '#E0F2FE', fg: '#0369A1' },
  azure: { bg: '#EFF6FF', fg: '#1D7FE0' },
  teal: { bg: '#E6F4F1', fg: '#075E54' },
  amber: { bg: '#FEF3D8', fg: '#B45309' },
};
const SIC_CYCLE = ['sky', 'azure', 'teal', 'amber'] as const;
const ICON_KEYWORDS: [keyof typeof Ionicons.glyphMap, string[]][] = [
  ['cut-outline', ['haircut', 'cutting', 'cut']],
  ['sparkles-outline', ['keratin', 'facial', 'smooth', 'colour', 'color']],
  ['color-wand-outline', ['beard', 'shave', 'trim']],
  ['water-outline', ['spa', 'doodh', 'milk', 'sugar', 'blood']],
  ['basket-outline', ['atta', 'tel', 'oil', 'chawal', 'rice', 'grocery', 'saman']],
  ['heart-outline', ['consult', 'checkup', 'clinic', 'ilaaj']],
  ['book-outline', ['course', 'class', 'maths', 'math', 'science', 'padhai']],
];
function serviceIcon(name: string): keyof typeof Ionicons.glyphMap {
  const low = name.toLowerCase();
  for (const [icon, words] of ICON_KEYWORDS) {
    if (words.some((w) => low.includes(w))) return icon;
  }
  return 'pricetag-outline';
}
function sicOf(item: ServiceItem, index: number): { bg: string; fg: string } {
  const key = item.sic_class ?? SIC_CYCLE[index % SIC_CYCLE.length];
  return SIC[key] ?? SIC.sky;
}

// Backend 409 ke do roop: sane_warning (price/duration ajeeb —
// confirm karke confirm_sane:true ke saath dobara bhejo, tabhi
// save) aur duplicate_service (saaf error, confirm ka raasta
// nahi). Dono ka message server se aata hai, wahi dikhao.
function serviceConflictOf(e: unknown, code: string): string | null {
  return e instanceof ApiError &&
    e.status === 409 &&
    (e.code as string) === code
    ? e.message
    : null;
}

function staffNames(s: ServiceItem): string[] {
  if (s.staff_names?.length) return s.staff_names;
  if (s.staff_chips?.length) return s.staff_chips.map((c) => c.name);
  if (s.staff?.length) return s.staff.map((c) => c.name);
  return [];
}

export function ServicesScreen() {
  const { t, lang } = useI18n();
  const { state } = useSession();
  // Owner gating pakki: user na aaya ho to owner UI nahi
  // (audit medium — offline restore me user null ho sakta hai).
  const isOwner = state.status === 'signedIn' && state.user?.role === 'owner';
  const biz = state.status === 'signedIn' ? state.business : null;
  const q = useQuery({
    queryKey: ['services'],
    queryFn: () => apiRequest<ServicesData>('/services'),
  });
  const items = q.data?.items ?? q.data?.services ?? [];
  const bizType = normBizType(q.data?.business_type ?? biz?.business_type ?? biz?.type);
  const cat = categoryWords(bizType, lang);

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle
        title={cat.services}
        sub={isOwner ? t('svc.sub_owner') : t('svc.sub_staff')}
      />
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? (
        <ErrorCard onRetry={() => void q.refetch()} />
      ) : null}
      {q.data && items.length === 0 ? (
        <EmptyCard big={t('svc.empty')} sub={t('svc.empty_sub')} />
      ) : null}
      {items.length ? (
        <View style={styles.rows}>
          {items.map((s, i) => (
            <FxSlide key={s.id} index={i}>
              <ServiceRow
                item={s}
                index={i}
                isOwner={isOwner}
                bizType={bizType}
                last={i === items.length - 1}
              />
            </FxSlide>
          ))}
        </View>
      ) : null}
      {isOwner && q.data ? <AddService bizType={bizType} /> : null}
      <View style={styles.noteCard}>
        <Ionicons
          name="pricetag-outline"
          size={17}
          color={colors.accentDeep}
          style={styles.noteIcon}
        />
        <Text style={styles.noteCardText}>
          {t('svc.note')}
          <Text style={styles.noteBold}>{t('svc.note_bold')}</Text>.
        </Text>
      </View>
    </ScreenScroll>
  );
}

function PriceText({ item }: { item: ServiceItem }) {
  const { t } = useI18n();
  const price = priceOf(item);
  const offer = offerOf(item);
  if (price === null) return <Text style={styles.price}>—</Text>;
  if (offer !== null) {
    return (
      <View style={styles.priceCol}>
        <View style={styles.priceLine}>
          <Text style={styles.oldPrice}>{price === 0 ? t('svc.free') : money(price)}</Text>
          <Text style={styles.price}>{offer === 0 ? t('svc.free') : money(offer)}</Text>
        </View>
        <View style={styles.offerChip}>
          <Text style={styles.offerText}>
            {t('svc.offer_less', { amt: money(price - offer) })}
          </Text>
        </View>
      </View>
    );
  }
  return <Text style={styles.price}>{price === 0 ? t('svc.free') : money(price)}</Text>;
}

function ServiceRow({
  item,
  index,
  isOwner,
  bizType,
  last,
}: {
  item: ServiceItem;
  index: number;
  isOwner: boolean;
  bizType: string;
  last?: boolean;
}) {
  const { t } = useI18n();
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
      // Explicit active bhejo (backend contract) — retry par
      // ulta flip nahi hoga, missing par 422 aata hai.
      await apiRequest(`/services/${item.id}/toggle`, {
        method: 'POST',
        body: { active: !active },
      });
      showToast(t(active ? 'svc.off_toast' : 'svc.on_toast', { name }));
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
        <View style={[styles.iconBox, { backgroundColor: sicOf(item, index).bg }]}>
          <Ionicons
            name={serviceIcon(name)}
            size={21}
            color={sicOf(item, index).fg}
          />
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
              accessibilityLabel={t('svc.change_price_of', { name })}
              style={styles.priceBtn}
            >
              <PriceText item={item} />
              <Ionicons name="pencil-outline" size={14} color="#4D6F8F" />
            </FxButton>
            <Pressable
              onPress={() => void toggle()}
              disabled={toggling}
              accessibilityRole="switch"
              accessibilityState={{ checked: active, disabled: toggling }}
              accessibilityLabel={t('svc.switch_of', { name })}
              hitSlop={10}
              style={[
                styles.bigSwitch,
                active ? styles.bigSwitchOn : styles.bigSwitchOff,
                toggling && styles.bigSwitchBusy,
              ]}
            >
              <View style={styles.bigThumb} />
            </Pressable>
          </>
        ) : (
          <View style={styles.staffPrice}>
            <PriceText item={item} />
            <Badge kind={active ? 'ok' : 'cold'} label={active ? t('audit.on') : t('audit.off')} />
          </View>
        )}
      </View>
      <View style={styles.staffRow}>
        <Text style={styles.staffLabel}>{t('svc.who')}</Text>
        {item.staff_all ? (
          <View style={styles.staffChip}>
            <Text style={styles.staffChipText}>{t('audit.all_staff')}</Text>
          </View>
        ) : staff.length === 0 ? (
          <View style={styles.staffChip}>
            <Text style={styles.staffChipText}>{t('audit.no_staff_mapped')}</Text>
          </View>
        ) : (
          staff.map((n, ci) => (
            <View key={`${n}-${ci}`} style={styles.staffChip}>
              <Text style={styles.staffChipText}>{n}</Text>
            </View>
          ))
        )}
      </View>
      {isOwner && editing ? (
        <ServiceEditor item={item} bizType={bizType} onClose={() => setEditing(false)} />
      ) : null}
    </View>
  );
}

function useServiceForm(
  initial: { name: string; price: string; duration: string; unit: string },
  bizType: string,
) {
  const [name, setName] = useState(initial.name);
  const [price, setPrice] = useState(initial.price);
  const [duration, setDuration] = useState(initial.duration);
  const [unit, setUnit] = useState(initial.unit);
  const priceNum = Number(price);
  const durationNum = Number(duration);
  const isKirana = bizType === 'kirana';
  const valid =
    name.trim().length > 0 &&
    price.trim() !== '' &&
    Number.isFinite(priceNum) &&
    priceNum >= 0 &&
    priceNum <= 10000000 &&
    // Kirana par duration zabardasti nahi, unit label hai (audit 26).
    (isKirana ||
      (duration.trim() !== '' &&
        Number.isFinite(durationNum) &&
        durationNum >= 5 &&
        durationNum <= 600));
  return { name, setName, price, setPrice, duration, setDuration, unit, setUnit, priceNum, durationNum, valid, isKirana };
}

function FormFields({
  form,
  nameLabel,
}: {
  form: ReturnType<typeof useServiceForm>;
  nameLabel: string;
}) {
  const { t } = useI18n();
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
          <Text style={styles.fieldLabel}>{t('svc.price')}</Text>
          <TextInput
            value={form.price}
            onChangeText={(v) => form.setPrice(v.replace(/[^0-9]/g, ''))}
            keyboardType="number-pad"
            accessibilityLabel={t('svc.price')}
            style={styles.input}
          />
        </View>
        <View style={styles.edCol}>
          <Text style={styles.fieldLabel}>
            {form.isKirana ? t('svc.unit') : t('svc.duration')}
          </Text>
          {form.isKirana ? (
            <TextInput
              value={form.unit}
              onChangeText={form.setUnit}
              maxLength={30}
              accessibilityLabel={t('svc.unit')}
              style={styles.input}
            />
          ) : (
            <TextInput
              value={form.duration}
              onChangeText={(v) => form.setDuration(v.replace(/[^0-9]/g, ''))}
              keyboardType="number-pad"
              accessibilityLabel={t('svc.duration')}
              style={styles.input}
            />
          )}
        </View>
      </View>
    </>
  );
}

function ServiceEditor({ item, bizType, onClose }: { item: ServiceItem; bizType: string; onClose: () => void }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const oldPrice = priceOf(item);
  const form = useServiceForm(
    {
      name: item.name ?? '',
      price: oldPrice === null ? '' : String(oldPrice),
      // Duration na ho to chup-chaap 30 save nahi (audit medium).
      duration: item.duration_min ? String(item.duration_min) : '',
      unit: item.unit_label ?? '',
    },
    bizType,
  );
  const [saveState, setSaveState] = useState<FxButtonState>('idle');
  const [confirmKind, setConfirmKind] = useState<'free' | 'big' | null>(null);
  // Server ki sane chetaavni (409) — popup me dikhegi; confirm
  // par confirm_sane:true ke saath dobara, cancel par kuch save
  // nahi (form jaisa hai waisa rehta hai).
  const [saneWarning, setSaneWarning] = useState<string | null>(null);
  const lock = useRef(false);
  const busy = saveState !== 'idle';

  async function save(confirmSane = false) {
    if (!form.valid || lock.current) return;
    lock.current = true;
    setSaveState('busy');
    try {
      await apiRequest(`/services/${item.id}/update`, {
        method: 'POST',
        body: {
          name: form.name.trim(),
          price_inr: Math.round(form.priceNum),
          ...(form.isKirana
            ? { unit_label: form.unit.trim() || null }
            : { duration_min: Math.round(form.durationNum) }),
          ...(confirmSane ? { confirm_sane: true } : {}),
        },
      });
      setSaveState('success');
      showToast(t('svc.live_toast'), 'success');
      void qc.invalidateQueries({ queryKey: ['services'] });
      void qc.invalidateQueries({ queryKey: ['home'] });
      setTimeout(onClose, 900);
    } catch (e) {
      setSaveState('idle');
      const warning = confirmSane
        ? null
        : serviceConflictOf(e, 'sane_warning');
      if (warning) {
        setSaneWarning(warning);
      } else {
        // Duplicate 409 ka saaf server message waisa hi;
        // baaki galtiyon par aam mapped error.
        showToast(
          serviceConflictOf(e, 'duplicate_service') ?? actionError(e),
          'error',
        );
      }
    } finally {
      lock.current = false;
    }
  }


  return (
    <View style={styles.editor}>
      <FormFields form={form} nameLabel={t(form.isKirana ? 'svc.item_name' : 'svc.name')} />
      <View style={styles.edRow}>
        <FxButton
          variant="confirm"
          state={saveState}
          disabled={!form.valid}
          onPress={() => {
            // Badi price change par confirm (web wala niyam):
            // Free, ya >=50% badlav — 10x typo rukega.
            if (form.priceNum === 0 && (oldPrice ?? 0) > 0) {
              setConfirmKind('free');
            } else if (
              oldPrice !== null &&
              oldPrice > 0 &&
              Math.abs(form.priceNum - oldPrice) / oldPrice >= 0.5
            ) {
              setConfirmKind('big');
            } else {
              void save();
            }
          }}
          accessibilityLabel={t('svc.save')}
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
              <Text style={styles.primaryText}>{t('svc.save')}</Text>
            </>
          }
          successContent={
            <>
              <Ionicons name="checkmark-circle" size={20} color="#15803D" />
              <Text style={styles.successText}>{t('svc.saved')}</Text>
            </>
          }
        >
          <Text style={styles.primaryText}>{t('svc.save')}</Text>
        </FxButton>
        <Pressable
          onPress={onClose}
          disabled={busy}
          accessibilityRole="button"
          accessibilityLabel={t('common.close')}
          hitSlop={6}
          style={({ pressed }) => [styles.ghostBtn, pressed && styles.pressed]}
        >
          <Text style={styles.ghostText}>{t('common.close')}</Text>
        </Pressable>
      </View>
      <Text style={styles.noteText}>
        {t('svc.note_time')}
        <Text style={styles.noteBold}>
          {form.isKirana ? form.unit.trim() || '—' : `${form.duration || '—'} min`}
        </Text>
        {t('svc.note_new_a')}
        <Text style={styles.noteBold}>{t('svc.note_new_b')}</Text>
        {t('svc.note_new_c')}
      </Text>
      <Text style={styles.noteText}>
        <Text style={styles.noteBold}>{t('svc.note_existing_b')}</Text>
        {t('svc.note_existing_c')}
      </Text>
      {form.valid ? (
        <Text style={styles.aiSay}>
          {t('svc.ai_say')}{' '}
          <Text style={styles.noteBold}>
            {form.name.trim()} ₹{Math.round(form.priceNum)}
          </Text>
        </Text>
      ) : null}

      <ConfirmPopup
        visible={confirmKind !== null}
        icon="pricetag-outline"
        title={t('hf.sure')}
        message={
          confirmKind === 'free'
            ? t('svc.free_q')
            : t('svc.big_price_q', {
                old: money(oldPrice),
                new: money(Math.round(form.priceNum)),
              })
        }
        confirmLabel={t('common.confirm_yes')}
        cancelLabel={t('common.confirm_no')}
        onConfirm={() => {
          setConfirmKind(null);
          void save();
        }}
        onCancel={() => setConfirmKind(null)}
      />
      <ConfirmPopup
        visible={saneWarning !== null}
        icon="alert-circle-outline"
        title={t('hf.sure')}
        message={saneWarning ?? ''}
        confirmLabel={t('common.confirm_yes')}
        cancelLabel={t('common.confirm_no')}
        onConfirm={() => {
          setSaneWarning(null);
          void save(true);
        }}
        onCancel={() => setSaneWarning(null)}
      />
    </View>
  );
}

function AddService({ bizType }: { bizType: string }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [open, setOpen] = useState(false);
  const form = useServiceForm({ name: '', price: '', duration: '', unit: '' }, bizType);
  const [addState, setAddState] = useState<FxButtonState>('idle');
  // Server ki sane chetaavni (409) — editor wala hi niyam:
  // confirm par confirm_sane:true dobara, cancel par kuch save
  // nahi, form khula rehta hai.
  const [saneWarning, setSaneWarning] = useState<string | null>(null);
  const lock = useRef(false);

  async function add(confirmSane = false) {
    if (!form.valid || lock.current) return;
    lock.current = true;
    setAddState('busy');
    try {
      await apiRequest('/services', {
        method: 'POST',
        body: {
          name: form.name.trim(),
          price_inr: Math.round(form.priceNum),
          ...(form.isKirana
            ? { unit_label: form.unit.trim() || null }
            : { duration_min: Math.round(form.durationNum) }),
          ...(confirmSane ? { confirm_sane: true } : {}),
        },
      });
      setAddState('success');
      showToast(t('svc.added_toast', { name: form.name.trim() }), 'success');
      void qc.invalidateQueries({ queryKey: ['services'] });
      void qc.invalidateQueries({ queryKey: ['home'] });
      setTimeout(() => {
        setAddState('idle');
        setOpen(false);
        form.setName('');
        form.setPrice('');
        form.setDuration('');
        form.setUnit('');
      }, 900);
    } catch (e) {
      setAddState('idle');
      const warning = confirmSane
        ? null
        : serviceConflictOf(e, 'sane_warning');
      if (warning) {
        setSaneWarning(warning);
      } else {
        // Duplicate 409 ka saaf server message waisa hi;
        // baaki galtiyon par aam mapped error.
        showToast(
          serviceConflictOf(e, 'duplicate_service') ?? actionError(e),
          'error',
        );
      }
    } finally {
      lock.current = false;
    }
  }

  if (!open) {
    return (
      <FxButton
        variant="tap"
        onPress={() => setOpen(true)}
        accessibilityLabel={t(form.isKirana ? 'svc.add_item' : 'svc.add')}
        style={styles.addRow}
      >
        <Ionicons name="add" size={17} color={colors.brandDeep} />
        <Text style={styles.addText}>{t(form.isKirana ? 'svc.add_item' : 'svc.add')}</Text>
      </FxButton>
    );
  }

  return (
    <View style={styles.addCard}>
      <FormFields form={form} nameLabel={t(form.isKirana ? 'svc.item_name' : 'svc.name')} />
      <View style={styles.edRow}>
        <FxButton
          variant="morph"
          state={addState}
          disabled={!form.valid}
          onPress={() => void add()}
          accessibilityLabel={t(form.isKirana ? 'svc.add_item' : 'svc.add')}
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
              <Text style={styles.primaryText}>{t(form.isKirana ? 'svc.add_item' : 'svc.add')}</Text>
            </>
          }
          successContent={
            <>
              <Ionicons name="checkmark-circle" size={20} color="#15803D" />
              <Text style={styles.successText}>{t('svc.added')}</Text>
            </>
          }
        >
          <Ionicons name="add" size={18} color="#fff" />
          <Text style={styles.primaryText}>{t(form.isKirana ? 'svc.add_item' : 'svc.add')}</Text>
        </FxButton>
        <Pressable
          onPress={() => setOpen(false)}
          disabled={addState !== 'idle'}
          accessibilityRole="button"
          accessibilityLabel={t('common.close')}
          hitSlop={6}
          style={({ pressed }) => [styles.ghostBtn, pressed && styles.pressed]}
        >
          <Text style={styles.ghostText}>{t('common.close')}</Text>
        </Pressable>
      </View>
      <ConfirmPopup
        visible={saneWarning !== null}
        icon="alert-circle-outline"
        title={t('hf.sure')}
        message={saneWarning ?? ''}
        confirmLabel={t('common.confirm_yes')}
        cancelLabel={t('common.confirm_no')}
        onConfirm={() => {
          setSaneWarning(null);
          void add(true);
        }}
        onCancel={() => setSaneWarning(null)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 16,
    overflow: 'hidden',
    shadowColor: '#0F2D5A',
    shadowOpacity: 0.05,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 2 },
    elevation: 1,
  },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  rowOff: { backgroundColor: '#F8FAFC' }, // band service: halka bg, opacity nahi
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 14,
    paddingTop: 14,
    paddingBottom: 10,
  },
  iconBox: {
    width: 42,
    height: 42,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  who: { flex: 1 },
  name: { fontFamily: fonts.bodySemi, fontSize: 16, color: colors.ink2 },
  sub: { fontFamily: fonts.bodyMedium, fontSize: 13, color: '#45698C', marginTop: 1 },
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
  price: { fontFamily: fonts.bodyBold, fontSize: 16.5, color: colors.ink2 },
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
  bigSwitch: {
    width: 58,
    height: 34,
    borderRadius: 999,
    padding: 3,
    justifyContent: 'center',
  },
  bigSwitchOn: { backgroundColor: colors.brand, alignItems: 'flex-end' },
  bigSwitchOff: { backgroundColor: '#D4D4D8', alignItems: 'flex-start' },
  bigSwitchBusy: { opacity: 0.55 },
  bigThumb: {
    width: 28,
    height: 28,
    borderRadius: 999,
    backgroundColor: '#fff',
    shadowColor: '#000',
    shadowOpacity: 0.22,
    shadowRadius: 3,
    shadowOffset: { width: 0, height: 2 },
    elevation: 2,
  },
  staffPrice: { alignItems: 'flex-end', gap: 4 },
  staffRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 14,
    paddingBottom: 14,
  },
  staffLabel: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: '#45698C' },
  staffChip: {
    backgroundColor: colors.surface3,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 999,
    paddingVertical: 4,
    paddingHorizontal: 10,
  },
  staffChipText: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: colors.brandInk },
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
    minHeight: 43,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    backgroundColor: '#fff',
    paddingVertical: 9,
    paddingHorizontal: 12,
    fontFamily: fonts.body,
    fontSize: 15,
    color: colors.ink2,
  },
  edRow: { flexDirection: 'row', gap: 8, marginTop: 2 },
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
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 14,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    overflow: 'hidden',
  },
  btnBg: { position: 'absolute', left: 0, right: 0, top: 0, bottom: 0 },
  primaryText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
  successText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#15803D' },
  ghostBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 13,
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
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: colors.surface,
    shadowColor: '#0F2D5A',
    shadowOpacity: 0.05,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 2 },
    elevation: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    overflow: 'hidden',
  },
  addText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
  noteCard: {
    flexDirection: 'row',
    gap: 10,
    backgroundColor: '#EFF6FF',
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 16,
    paddingVertical: 13,
    paddingHorizontal: 15,
  },
  noteIcon: { marginTop: 2 },
  noteCardText: {
    flex: 1,
    fontFamily: fonts.bodyMedium,
    fontSize: 13.5,
    lineHeight: 21,
    color: colors.ink2,
  },
  noteBold: { fontFamily: fonts.bodyBold },
});
