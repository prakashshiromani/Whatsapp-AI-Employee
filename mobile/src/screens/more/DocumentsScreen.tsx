// Documents — web documents.html + _draft_panel.html hu-bahu:
// owner ke liye upload dabba (Document type, Choose PDF, Upload),
// price draft panel (stats, dikkat, rows, Confirm/Discard),
// Uploaded documents + Old versions list, status badge, delete.
// Shabd web i18n.py English. Upload multipart hai isliye apiRequest
// (JSON) nahi chalega — neeche fetch + refreshTokens helper hai.
import { Ionicons } from '@expo/vector-icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as DocumentPicker from 'expo-document-picker';
import { Fragment, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { ApiError, apiRequest, apiUpload, appendFilePart } from '../../api/client';
import { useSession } from '../../auth/session';
import { useActionError } from '../../components/ActionUi';
import { ConfirmPopup } from '../../components/ConfirmPopup';
import {
  Badge,
  ErrorCard,
  FxSlide,
  LoadingCard,
  LoadMoreButton,
  money,
  PageTitle,
  relTime,
  ScreenScroll,
  SectionHead,
  type BadgeKind,
} from '../../components/DataUi';
import { FxButton, type FxButtonState } from '../../components/FxButton';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useToast } from '../../components/Toast';
import { useI18n } from '../../i18n';
import { dedupeById, useVisibleCount } from '../../listHelpers';
import { colors, fonts, radius } from '../../theme';

// Backend field naam thode alag ho sakte hain — sab optional.
export interface DraftRow {
  id?: number | string;
  name?: string | null;
  price?: string | number | null;
  price_inr?: number | null;
  price_raw?: number | null;
  live_price?: string | number | null;
  live_price_inr?: number | null;
  live_name?: string | null;
  diff_label?: string | null;
  diff_kind?: string | null; // up | down | new | same | live
  duration_min?: number | null;
}

export interface PriceDraft {
  doc_id?: number | string | null;
  document_id?: number | string | null;
  rows?: DraftRow[] | null;
  summary?: {
    total?: number;
    changed?: number;
    new?: number;
    same?: number;
    net_label?: string | null;
    net_kind?: string | null;
  } | null;
  issues?: { level?: string; code?: string; message?: string }[] | null;
  can_confirm?: boolean | null;
  can_rollback?: boolean | null;
  removed_services?: (string | { name?: string })[] | null;
  profile_changes?: { label: string; old?: unknown; new?: unknown }[] | Record<string, unknown> | null;
  audience_change?: { old?: unknown; new?: unknown } | string | null;
  faqs?: { q?: string; question?: string; a?: string; answer?: string }[] | null;
  confirmed?: boolean | null;
  status?: string | null;
}

export interface DocumentItem {
  id: number;
  name?: string | null;
  filename?: string | null;
  kind?: string | null;
  kind_label?: string | null;
  status?: string | null;
  status_label?: string | null;
  size_bytes?: number | null;
  size?: number | null;
  chunk_count?: number | null;
  processing?: boolean | null;
  draft?: PriceDraft | null;
  created_at?: string | null;
  updated_at?: string | null;
  when?: string | null;
}

interface DocumentsData {
  items?: DocumentItem[];
  documents?: DocumentItem[];
  draft?: PriceDraft | null;
  total?: number;
}

const KINDS = [
  { value: 'price_list', labelKey: 'doc.kind_price' },
  { value: 'faq', labelKey: 'doc.kind_faq' },
  { value: 'policy', labelKey: 'doc.kind_policy' },
  { value: 'menu', labelKey: 'doc.kind_menu' },
] as const;

type DocKind = (typeof KINDS)[number]['value'];

function docName(d: DocumentItem): string {
  return d.filename ?? d.name ?? 'Document';
}
function kindLabel(
  d: DocumentItem,
  t: (k: string) => string,
): string {
  const found = KINDS.find((k) => k.value === d.kind);
  if (found) return t(found.labelKey);
  return t('more.documents');
}
function isProcessing(d: DocumentItem): boolean {
  const s = (d.status ?? '').toLowerCase();
  return !!d.processing || s === 'processing' || s === 'reading' || s === 'pending' || s === 'queued';
}
function statusBadge(
  d: DocumentItem,
  t: (k: string) => string,
): { kind: BadgeKind; label: string } {
  const s = (d.status ?? '').toLowerCase();
  if (s === 'indexed' || s === 'ready') return { kind: 'ok', label: t('doc.ready') };
  if (s === 'failed' || s === 'error') return { kind: 'bad', label: t('doc.failed') };
  if (s === 'superseded') return { kind: 'cold', label: t('doc.old_version') };
  if (isProcessing(d)) return { kind: 'warm', label: t('doc.reading') };
  if (s === 'uploaded' || s === '') return { kind: 'info', label: t('doc.uploaded') };
  return { kind: 'info', label: t('audit.unknown') };
}

export function DocumentsScreen({
  onOpenTestChat,
}: {
  onOpenTestChat?: () => void;
}) {
  const { t } = useI18n();
  const { state } = useSession();
  const isOwner = state.status === 'signedIn' && state.user?.role === 'owner';
  const q = useQuery({
    queryKey: ['documents'],
    queryFn: () => apiRequest<DocumentsData>('/documents'),
    // Koi document padha ja raha ho to list khud taaza hoti rahe —
    // Ready hote hi badge badal jayega, jhootha Ready kabhi nahi.
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? query.state.data?.documents ?? [];
      return items.some(isProcessing) ? 5000 : false;
    },
  });
  const items = dedupeById(q.data?.items ?? q.data?.documents ?? []);
  const live = items.filter((d) => d.status !== 'superseded');
  const old = items.filter((d) => d.status === 'superseded');
  // Audit3-D: pehle 30-30, "Aur dikhao" par badhe.
  const liveVisible = useVisibleCount(30);
  const oldVisible = useVisibleCount(30);
  const { shown: shownLive, hasMore: hasMoreLive } =
    liveVisible.slice(live);
  const { shown: shownOld, hasMore: hasMoreOld } =
    oldVisible.slice(old);
  // Draft upar wale field me ya kisi document ke andar — dono chalega.
  const draft =
    q.data?.draft ?? items.find((d) => d.draft)?.draft ?? null;

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()} query={q}>
      <PageTitle
        title={t('more.documents')}
        sub={t('doc.answers_from')}
      />
      {isOwner ? (
        <UploadCard />
      ) : (
        <BoldNote>{t('doc.owner_only_a')}<Text style={styles.bold}>{t('doc.owner_only_b')}</Text>{t('doc.owner_only_c')}</BoldNote>
      )}
      {!q.data && q.isPending ? <LoadingCard /> : null}
      {!q.data && q.isError ? (
        <ErrorCard onRetry={() => void q.refetch()} />
      ) : null}
      {draft ? (
        <FxSlide index={0}>
          <DraftPanel draft={draft} isOwner={isOwner} />
        </FxSlide>
      ) : null}
      {q.data && items.length === 0 ? (
        <View style={styles.emptyCard}>
          <Text style={styles.emptyBig}>{t('home.no_docs')}</Text>
          <Text style={styles.emptySub}>
            {t('doc.empty_a')}
            <Text style={styles.bold}>{t('doc.empty_b')}</Text>
            {t('doc.empty_c')}
          </Text>
        </View>
      ) : null}
      {live.length ? (
        <View>
          <SectionHead title={t('doc.uploaded_docs', { n: String(live.length) })} />
          <View style={styles.rows}>
            {shownLive.map((d, i) => (
              <FxSlide key={`doc-${d.id}`} index={i}>
                <DocRow
                  doc={d}
                  isOwner={isOwner}
                  last={i === shownLive.length - 1}
                  onOpenTestChat={onOpenTestChat}
                />
              </FxSlide>
            ))}
          </View>
          <LoadMoreButton hasMore={hasMoreLive} onPress={liveVisible.showMore} />
        </View>
      ) : null}
      {old.length ? (
        <View>
          <SectionHead title={t('doc.old_versions')} />
          <View style={styles.rows}>
            {shownOld.map((d, i) => (
              <FxSlide key={`doc-old-${d.id}`} index={i}>
                <DocRow
                  doc={d}
                  isOwner={isOwner}
                  last={i === shownOld.length - 1}
                  onOpenTestChat={onOpenTestChat}
                />
              </FxSlide>
            ))}
          </View>
          <LoadMoreButton hasMore={hasMoreOld} onPress={oldVisible.showMore} />
        </View>
      ) : null}
      <BoldNote icon="shield-checkmark-outline">
        {t('doc.note_a')}
        <Text style={styles.bold}>{t('doc.note_b')}</Text>
        {t('doc.note_c')}
        <Text style={styles.bold}>{t('doc.note_d')}</Text>.
      </BoldNote>
    </ScreenScroll>
  );
}


/** NoteLine jaisa, lekin important shabd bold (web <b> wala niyam). */
function BoldNote({ icon = 'information-circle-outline', children }: {
  icon?: keyof typeof Ionicons.glyphMap;
  children: React.ReactNode;
}) {
  return (
    <View style={styles.boldNote}>
      <Ionicons name={icon} size={18} color={colors.muted} />
      <Text style={styles.boldNoteText}>{children}</Text>
    </View>
  );
}

// Multipart upload client.ts ke apiUpload se — wahi token,
// token_expired par ek refresh, har upload par rotation nahi.
async function uploadDocument(
  file: { uri: string; name: string; mimeType?: string | null },
  kind: DocKind,
): Promise<void> {
  await apiUpload('/documents/upload', async () => {
    const form = new FormData();
    form.append('kind', kind);
    await appendFilePart(form, 'file', file, 'application/pdf');
    return form;
  });
}

function UploadCard() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [kind, setKind] = useState<DocKind>('price_list');
  const [picked, setPicked] = useState<{
    uri: string;
    name: string;
    size?: number | null;
    mimeType?: string | null;
  } | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [uploadState, setUploadState] = useState<FxButtonState>('idle');
  const lock = useRef(false);
  const busy = uploadState !== 'idle';

  async function pick() {
    if (lock.current) return;
    lock.current = true;
    try {
      const result = await DocumentPicker.getDocumentAsync({
        type: 'application/pdf',
        copyToCacheDirectory: true,
        multiple: false,
      });
      if (result.canceled || !result.assets?.length) return;
      const asset = result.assets[0];
      const isPdf =
        asset.mimeType === 'application/pdf' ||
        asset.name.toLowerCase().endsWith('.pdf');
      if (!isPdf) {
        setPicked(null);
        setFileError(t('doc.not_pdf'));
        return;
      }
      if (asset.size && asset.size > 10 * 1024 * 1024) {
        setPicked(null);
        setFileError(
          t('doc.too_big', { mb: (asset.size / (1024 * 1024)).toFixed(1) }),
        );
        return;
      }
      setFileError(null);
      setPicked({
        uri: asset.uri,
        name: asset.name,
        size: asset.size,
        mimeType: asset.mimeType,
      });
    } catch {
      setFileError(t('doc.picker_fail'));
    } finally {
      lock.current = false;
    }
  }

  async function upload() {
    if (!picked || lock.current) return;
    lock.current = true;
    setUploadState('busy');
    try {
      await uploadDocument(picked, kind);
      setUploadState('success');
      showToast(t('doc.uploaded_toast'), 'success');
      void qc.invalidateQueries({ queryKey: ['documents'] });
      void qc.invalidateQueries({ queryKey: ['home'] });
      setTimeout(() => {
        setUploadState('idle');
        setPicked(null);
      }, 1000);
    } catch (e) {
      setUploadState('idle');
      showToast(
        e instanceof ApiError &&
          (e.code === 'validation_error' ||
            e.code === 'server_error' ||
            e.code === 'network_error')
          ? e.message
          : actionError(e),
        'error',
      );
    } finally {
      lock.current = false;
    }
  }

  return (
    <View style={styles.dropzone}>
      <Ionicons name="cloud-upload-outline" size={34} color={colors.brand} />
      <Text style={styles.dropTitle}>{t('doc.add_pdf')}</Text>
      <Text style={styles.dropSub}>{t('doc.pdf_upto')}</Text>

      <Text style={styles.fieldLabel}>{t('doc.type')}</Text>
      <View style={styles.kindRow}>
        {KINDS.map((k) => {
          const activeKind = kind === k.value;
          return (
            <Pressable
              key={k.value}
              onPress={() => setKind(k.value)}
              disabled={busy}
              accessibilityRole="button"
              accessibilityLabel={t(k.labelKey)}
              accessibilityState={{ selected: activeKind }}
              hitSlop={6}
              style={({ pressed }) => [pressed && styles.chipPressed]}
            >
              {activeKind ? (
                <Gradient colors={GRADIENTS.chip} style={styles.kindChipActive}>
                  <Text style={styles.kindTextActive}>{t(k.labelKey)}</Text>
                </Gradient>
              ) : (
                <View style={styles.kindChip}>
                  <Text style={styles.kindText}>{t(k.labelKey)}</Text>
                </View>
              )}
            </Pressable>
          );
        })}
      </View>
      {kind === 'price_list' ? (
        <Text style={styles.warnNote}>
          {t('doc.warn_a')}
          <Text style={styles.bold}>{t('doc.warn_b')}</Text>
          {t('doc.warn_c')}
          <Text style={styles.bold}>{t('doc.warn_d')}</Text>
          {t('doc.warn_e')}
        </Text>
      ) : null}

      <FxButton
        variant="magnetic"
        disabled={busy}
        onPress={() => void pick()}
        accessibilityLabel={t('doc.choose_pdf')}
        style={styles.pickBtn}
      >
        <Ionicons name="document-text-outline" size={19} color={colors.brandDeep} />
        <Text style={styles.pickText}>{t('doc.choose_pdf')}</Text>
      </FxButton>
      {picked ? (
        <Text style={styles.fileName}>
          {t('doc.chosen', { name: picked.name })}
          {picked.size
            ? ` (${(picked.size / (1024 * 1024)).toFixed(1)} MB)`
            : ''}
        </Text>
      ) : null}
      {fileError ? (
        <Text style={styles.fileError} accessibilityRole="alert">
          {fileError}
        </Text>
      ) : null}
      <FxButton
        variant="liquid"
        state={uploadState}
        disabled={!picked}
        onPress={() => void upload()}
        accessibilityLabel={t('doc.upload')}
        outerStyle={styles.uploadOuter}
        style={styles.primaryBtn}
        background={
          <Gradient
            colors={picked ? GRADIENTS.primary : ['#B9CBDC', '#9FB6CC']}
            style={styles.btnBg}
          />
        }
        busyContent={
          <>
            <ActivityIndicator size="small" color="#fff" />
            <Text style={styles.primaryText}>{t('doc.uploading')}</Text>
          </>
        }
        successContent={
          <>
            <Ionicons name="checkmark-circle" size={20} color="#15803D" />
            <Text style={styles.successText}>{t('doc.uploaded')}</Text>
          </>
        }
      >
        <Ionicons name="cloud-upload-outline" size={19} color="#fff" />
        <Text style={styles.primaryText}>{t('home.upload_pdf')}</Text>
      </FxButton>
    </View>
  );
}

function priceLabel(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === '') return '—';
  return typeof v === 'number' ? money(v) : v;
}

function DraftPanel({ draft, isOwner }: { draft: PriceDraft; isOwner: boolean }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [confirmState, setConfirmState] = useState<FxButtonState>('idle');
  const [discardState, setDiscardState] = useState<FxButtonState>('idle');
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [rollbackState, setRollbackState] = useState<FxButtonState>('idle');
  const [editRow, setEditRow] = useState<string | null>(null);
  const [editName, setEditName] = useState('');
  const [editPrice, setEditPrice] = useState('');
  const [rowBusy, setRowBusy] = useState<string | null>(null);
  const [deleteRow, setDeleteRow] = useState<DraftRow | null>(null);
  const lock = useRef(false);
  const confirmed = !!draft.confirmed || draft.status === 'confirmed';
  // Confirm tabhi jab backend pakka true bheje (audit 19).
  const canConfirm = draft.can_confirm === true;
  const summary = draft.summary;
  const rows = draft.rows ?? [];
  const issues = draft.issues ?? [];
  const busy = confirmState !== 'idle' || discardState !== 'idle' || rollbackState !== 'idle' || rowBusy !== null;

  function refreshAll() {
    void qc.invalidateQueries({ queryKey: ['documents'] });
    void qc.invalidateQueries({ queryKey: ['services'] });
    void qc.invalidateQueries({ queryKey: ['home'] });
  }

  async function approve() {
    if (lock.current || !canConfirm || confirmState !== 'idle') return;
    lock.current = true;
    setConfirmState('busy');
    try {
      await apiRequest('/documents/draft/confirm', { method: 'POST', body: {} });
      setConfirmState('success');
      showToast(t('doc.live'), 'success');
      refreshAll();
      setTimeout(() => setConfirmState('idle'), 1500);
    } catch (e) {
      setConfirmState('idle');
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
    }
  }

  async function discard() {
    if (lock.current || discardState !== 'idle') return;
    lock.current = true;
    setDiscardState('busy');
    try {
      await apiRequest('/documents/draft/discard', { method: 'POST', body: {} });
      setDiscardState('success');
      showToast(t('doc.discarded_toast'));
      refreshAll();
      setTimeout(() => setDiscardState('idle'), 1500);
    } catch (e) {
      setDiscardState('idle');
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
    }
  }

  async function rollback() {
    if (lock.current || rollbackState !== 'idle') return;
    lock.current = true;
    setRollbackState('busy');
    try {
      await apiRequest('/documents/draft/rollback', { method: 'POST', body: {} });
      setRollbackState('success');
      showToast(t('doc.old_back'), 'success');
      refreshAll();
      setTimeout(() => setRollbackState('idle'), 1500);
    } catch (e) {
      setRollbackState('idle');
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
    }
  }

  async function saveRow(row: DraftRow) {
    const key = String(row.id);
    const price = Number(editPrice);
    if (lock.current || !editName.trim() || !Number.isFinite(price) || price < 0) return;
    lock.current = true;
    setRowBusy(key);
    try {
      await apiRequest(`/documents/draft/row/${row.id}/edit`, {
        method: 'POST',
        body: { name: editName.trim(), price_inr: price, duration_min: row.duration_min ?? null },
      });
      showToast(t('doc.row_updated'), 'success');
      setEditRow(null);
      refreshAll();
    } catch (e) {
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
      setRowBusy(null);
    }
  }

  async function removeRow(row: DraftRow) {
    if (lock.current) return;
    lock.current = true;
    setRowBusy(String(row.id));
    try {
      await apiRequest(`/documents/draft/row/${row.id}/delete`, { method: 'POST', body: {} });
      showToast(t('doc.row_removed'));
      refreshAll();
    } catch (e) {
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
      setRowBusy(null);
    }
  }

  return (
    <View style={styles.draft}>
      <View style={styles.draftHead}>
        <Text style={styles.draftTitle}>{t('doc.draft_check')}</Text>
        <Badge
          kind={confirmed ? 'ok' : 'warm'}
          label={confirmed ? t('doc.live') : t('doc.waiting')}
        />
      </View>

      {summary && !confirmed ? (
        <View style={styles.draftStats}>
          <View style={styles.draftStat}>
            <Text style={styles.draftStatNum}>{summary.total ?? rows.length}</Text>
            <Text style={styles.draftStatLabel}>{t('doc.services')}</Text>
          </View>
          <View style={styles.draftStat}>
            <Text style={[styles.draftStatNum, styles.statChanged]}>
              {summary.changed ?? '—'}
            </Text>
            <Text style={styles.draftStatLabel}>{t('doc.changed')}</Text>
          </View>
          <View style={styles.draftStat}>
            <Text style={[styles.draftStatNum, styles.statNew]}>
              {summary.new ?? '—'}
            </Text>
            <Text style={styles.draftStatLabel}>{t('doc.new')}</Text>
          </View>
          <View style={styles.draftStat}>
            <Text style={styles.draftStatNum}>{summary.net_label ?? '—'}</Text>
            <Text style={styles.draftStatLabel}>{t('doc.net_change')}</Text>
          </View>
        </View>
      ) : null}

      {!confirmed ? (
        <View style={styles.oldPriceNote}>
          <Ionicons name="information-circle-outline" size={17} color="#B45309" />
          <Text style={styles.oldPriceText}>
            {t('doc.before_a')}
            <Text style={styles.bold}>{t('doc.before_b')}</Text>
            {t('doc.before_c')}
            <Text style={styles.bold}>{t('doc.before_d')}</Text>
          </Text>
        </View>
      ) : null}

      {issues.length ? (
        <View style={styles.issuesBox}>
          <Text style={styles.issuesTitle}>{t('doc.please_note')}</Text>
          {issues.map((issue, i) => (
            <View key={`${issue.code ?? 'issue'}-${i}`} style={styles.issueRow}>
              <Ionicons
                name="warning-outline"
                size={16}
                color={issue.level === 'block' ? '#DC2626' : '#B45309'}
              />
              <Text
                style={[
                  styles.issueText,
                  issue.level === 'block' && styles.issueBlock,
                ]}
              >
                {issue.message ?? issue.code ?? ''}
              </Text>
            </View>
          ))}
        </View>
      ) : null}

      {(draft.removed_services?.length ||
        draft.profile_changes ||
        draft.audience_change ||
        draft.faqs?.length) ? (
        <View style={styles.issuesBox}>
          {draft.removed_services?.length ? (
            <Text style={styles.issueText}>
              <Text style={styles.bold}>{t('audit.removed_services')}: </Text>
              {draft.removed_services
                .map((x) => (typeof x === 'string' ? x : x.name ?? '—'))
                .join(', ')}
            </Text>
          ) : null}
          {draft.profile_changes ? (
            <Text style={styles.issueText}>
              <Text style={styles.bold}>{t('audit.profile_changes')}: </Text>
              {Array.isArray(draft.profile_changes)
                ? draft.profile_changes
                    .map((c) => `${c.label}: ${String(c.old ?? '—')} → ${String(c.new ?? '—')}`)
                    .join(' · ')
                : Object.entries(draft.profile_changes)
                    .map(([k, v]) => `${k}: ${String(v)}`)
                    .join(' · ')}
            </Text>
          ) : null}
          {draft.audience_change ? (
            <Text style={styles.issueText}>
              <Text style={styles.bold}>{t('audit.audience_change')}: </Text>
              {typeof draft.audience_change === 'string'
                ? draft.audience_change
                : `${String(draft.audience_change.old ?? '—')} → ${String(draft.audience_change.new ?? '—')}`}
            </Text>
          ) : null}
          {(draft.faqs ?? []).map((f, i) => (
            <Text key={i} style={styles.issueText}>
              <Text style={styles.bold}>{f.q ?? f.question ?? ''}</Text>
              {' — '}
              {t('audit.faq_answer')}: {f.a ?? f.answer ?? '—'}
            </Text>
          ))}
        </View>
      ) : null}

      {rows.length ? (
        <View style={styles.draftList}>
          {rows.map((row, i) => {
            const livePrice = row.live_price ?? row.live_price_inr;
            const newPrice = row.price ?? row.price_inr ?? row.price_raw;
            const diffKind = row.diff_kind ?? 'same';
            return (
              <Fragment key={row.id ?? `${row.name ?? 'row'}-${i}`}>
              <View
                style={[styles.draftRow, i < rows.length - 1 && styles.rowBorder]}
              >
                <View style={styles.who}>
                  <Text style={styles.name}>{row.name ?? 'Service'}</Text>
                  <Text style={styles.sub}>
                    {[
                      row.duration_min ? `${row.duration_min} min` : null,
                      row.live_name && row.live_name !== row.name
                        ? t('doc.live_as', { name: row.live_name })
                        : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </Text>
                </View>
                <View style={styles.draftPriceCol}>
                  {(diffKind === 'up' || diffKind === 'down') &&
                  livePrice !== null &&
                  livePrice !== undefined ? (
                    <Text style={styles.oldPrice}>{priceLabel(livePrice)}</Text>
                  ) : null}
                  <Text style={styles.price}>{priceLabel(newPrice)}</Text>
                </View>
                <View
                  style={[
                    styles.diffChip,
                    diffKind === 'up' && styles.diffUp,
                    diffKind === 'down' && styles.diffDown,
                    diffKind === 'new' && styles.diffNew,
                  ]}
                >
                  <Text
                    style={[
                      styles.diffText,
                      diffKind === 'up' && styles.diffTextUp,
                      diffKind === 'down' && styles.diffTextDown,
                      diffKind === 'new' && styles.diffTextNew,
                    ]}
                  >
                    {row.diff_label ?? '—'}
                  </Text>
                </View>
                {isOwner && !confirmed && row.id !== undefined ? (
                  <>
                    <Pressable
                      onPress={() => {
                        setEditRow(String(row.id));
                        setEditName(row.name ?? '');
                        setEditPrice(String(row.price_inr ?? row.price_raw ?? row.price ?? ''));
                      }}
                      disabled={busy}
                      accessibilityRole="button"
                      accessibilityLabel={t('doc.edit_row', { name: row.name ?? '' })}
                      hitSlop={10}
                    >
                      <Ionicons name="pencil-outline" size={18} color={colors.accentDeep} />
                    </Pressable>
                    <Pressable
                      onPress={() => setDeleteRow(row)}
                      disabled={busy}
                      accessibilityRole="button"
                      accessibilityLabel={t('doc.remove_row', { name: row.name ?? '' })}
                      hitSlop={10}
                    >
                      <Ionicons name="trash-outline" size={18} color="#DC2626" />
                    </Pressable>
                  </>
                ) : null}
              </View>
              {editRow === String(row.id) ? (
                <View style={styles.rowEditBox}>
                  <TextInput
                    value={editName}
                    onChangeText={setEditName}
                    placeholder={t('doc.service_name')}
                    accessibilityLabel={t('doc.service_name')}
                    style={[styles.rowInput, styles.rowInputName]}
                  />
                  <TextInput
                    value={editPrice}
                    onChangeText={setEditPrice}
                    placeholder={t('doc.price')}
                    keyboardType="numeric"
                    accessibilityLabel={t('doc.price')}
                    style={[styles.rowInput, styles.rowInputPrice]}
                  />
                  <Pressable
                    onPress={() => void saveRow(row)}
                    disabled={busy}
                    accessibilityRole="button"
                    accessibilityLabel={t('svc.save')}
                    hitSlop={6}
                    style={styles.rowSaveBtn}
                  >
                    <Text style={styles.rowSaveText}>{rowBusy === String(row.id) ? '…' : t('svc.save')}</Text>
                  </Pressable>
                  <Pressable
                    onPress={() => setEditRow(null)}
                    disabled={busy}
                    accessibilityRole="button"
                    accessibilityLabel={t('common.close')}
                    hitSlop={10}
                  >
                    <Ionicons name="close" size={20} color={colors.muted} />
                  </Pressable>
                </View>
              ) : null}
            </Fragment>
            );
          })}
        </View>
      ) : null}

      {isOwner && !confirmed ? (
        <>
          <FxButton
            variant="confirm"
            state={confirmState}
            disabled={!canConfirm || discardState !== 'idle'}
            onPress={() => void approve()}
            accessibilityLabel={t('doc.confirm_live')}
            outerStyle={styles.uploadOuter}
            style={styles.primaryBtn}
            background={
              <Gradient
                colors={canConfirm ? GRADIENTS.primary : ['#B9CBDC', '#9FB6CC']}
                style={styles.btnBg}
              />
            }
            busyContent={
              <>
                <ActivityIndicator size="small" color="#fff" />
                <Text style={styles.primaryText}>{t('doc.confirm_live')}</Text>
              </>
            }
            successContent={
              <>
                <Ionicons name="checkmark-circle" size={20} color="#15803D" />
                <Text style={styles.successText}>{t('doc.live')}</Text>
              </>
            }
          >
            <Ionicons name="checkmark" size={19} color="#fff" />
            <Text style={styles.primaryText}>{t('doc.confirm_live')}</Text>
          </FxButton>
          {!canConfirm ? (
            <Text style={styles.blockedText} accessibilityRole="alert">
              {t('doc.blocked')}
            </Text>
          ) : null}
          <FxButton
            variant="reject"
            state={discardState}
            disabled={busy && discardState === 'idle'}
            onPress={() => setConfirmDiscard(true)}
            accessibilityLabel={t('doc.discard')}
            rippleColor="rgba(220,38,38,0.16)"
            successColor="#FDECEC"
            style={styles.discardBtn}
            busyContent={
              <>
                <ActivityIndicator size="small" color="#DC2626" />
                <Text style={styles.discardText}>{t('doc.discard')}</Text>
              </>
            }
            successContent={
              <>
                <Ionicons name="close-circle" size={20} color="#DC2626" />
                <Text style={styles.discardText}>{t('doc.discarded')}</Text>
              </>
            }
          >
            <Text style={styles.discardText}>{t('doc.discard')}</Text>
          </FxButton>
          <ConfirmPopup
            visible={confirmDiscard}
            title={t('hf.sure')}
            message={t('doc.discard_q')}
            confirmLabel={t('doc.yes_sure')}
            cancelLabel={t('common.confirm_no')}
            danger
            busy={discardState === 'busy'}
            onConfirm={() => {
              setConfirmDiscard(false);
              void discard();
            }}
            onCancel={() => setConfirmDiscard(false)}
          />
        </>
      ) : null}
      {isOwner && (confirmed || draft.can_rollback) ? (
        <>
          <FxButton
            variant="border"
            state={rollbackState}
            disabled={busy && rollbackState === 'idle'}
            onPress={() => void rollback()}
            accessibilityLabel={t('doc.rollback_old')}
            style={styles.discardBtn}
            busyContent={
              <>
                <ActivityIndicator size="small" color={colors.accentDeep} />
                <Text style={styles.rollbackText}>{t('doc.rollback')}</Text>
              </>
            }
            successContent={
              <>
                <Ionicons name="checkmark-circle" size={20} color="#15803D" />
                <Text style={styles.successText}>{t('doc.old_back')}</Text>
              </>
            }
          >
            <Ionicons name="arrow-undo-outline" size={18} color={colors.accentDeep} />
            <Text style={styles.rollbackText}>{t('doc.rollback_old')}</Text>
          </FxButton>
        </>
      ) : null}
      <ConfirmPopup
        visible={deleteRow !== null}
        title={t('hf.sure')}
        message={t('doc.remove_row_q', { name: deleteRow?.name ?? '' })}
        confirmLabel={t('doc.yes_sure')}
        cancelLabel={t('common.confirm_no')}
        danger
        busy={rowBusy !== null}
        onConfirm={() => {
          const row = deleteRow;
          setDeleteRow(null);
          if (row) void removeRow(row);
        }}
        onCancel={() => setDeleteRow(null)}
      />
    </View>
  );
}

function DocRow({
  doc,
  isOwner,
  last,
  onOpenTestChat,
}: {
  doc: DocumentItem;
  isOwner: boolean;
  last?: boolean;
  onOpenTestChat?: () => void;
}) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { showToast } = useToast();
  const actionError = useActionError();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const lock = useRef(false);
  const badge = statusBadge(doc, t);
  const processing = isProcessing(doc);
  const when = doc.when
    ? doc.when
    : doc.created_at
      ? relTime(doc.created_at, t)
      : '';
  const size = doc.size_bytes ?? doc.size;

  async function remove() {
    if (lock.current) return;
    lock.current = true;
    setDeleting(true);
    try {
      await apiRequest(`/documents/${doc.id}/delete`, {
        method: 'POST',
        body: {},
      });
      showToast(t('doc.removed_toast'));
      void qc.invalidateQueries({ queryKey: ['documents'] });
      void qc.invalidateQueries({ queryKey: ['home'] });
    } catch (e) {
      showToast(actionError(e), 'error');
    } finally {
      lock.current = false;
      setDeleting(false);
    }
  }

  return (
    <View
      style={[
        styles.docRow,
        !last && styles.rowBorder,
        doc.status === 'superseded' && styles.rowOff,
      ]}
    >
      <View style={styles.iconBox}>
        <Ionicons name="document-text-outline" size={19} color={colors.accentDeep} />
      </View>
      <View style={styles.who}>
        <Text style={styles.name} numberOfLines={2}>
          {docName(doc)}
        </Text>
        <Text style={styles.sub}>
          {kindLabel(doc, t)}
          {when ? ` · ${when}` : ''}
          {size ? ` · ${(size / (1024 * 1024)).toFixed(1)} MB` : ''}
        </Text>
        {doc.chunk_count ? (
          <Text style={styles.sub}>{t('doc.read_parts', { n: String(doc.chunk_count) })}</Text>
        ) : null}
        {processing ? (
          <View style={styles.processingRow}>
            <ActivityIndicator size="small" color={colors.brand} />
            <Text style={styles.processingText}>{t('doc.reading')}</Text>
          </View>
        ) : null}
        {(doc.status === 'indexed' || doc.status === 'ready') && onOpenTestChat ? (
          <Pressable
            onPress={onOpenTestChat}
            accessibilityRole="button"
            accessibilityLabel={t('doc.try_test')}
            hitSlop={10}
            style={styles.testLink}
          >
            <Text style={styles.testLinkText}>{t('doc.try_test')} ›</Text>
          </Pressable>
        ) : null}
      </View>
      <Badge kind={badge.kind} label={badge.label} />
      {isOwner ? (
        <Pressable
          onPress={() => setConfirmDelete(true)}
          disabled={deleting}
          accessibilityRole="button"
          accessibilityLabel={t('doc.remove_row', { name: docName(doc) })}
          hitSlop={10}
          style={({ pressed }) => [styles.deleteBtn, pressed && styles.pressed]}
        >
          {deleting ? (
            <ActivityIndicator size="small" color="#DC2626" />
          ) : (
            <Ionicons name="trash-outline" size={19} color="#DC2626" />
          )}
        </Pressable>
      ) : null}
      <ConfirmPopup
        visible={confirmDelete}
        title={t('hf.sure')}
        message={t('doc.remove_q')}
        confirmLabel={t('doc.yes_sure')}
        cancelLabel={t('common.confirm_no')}
        danger
        busy={deleting}
        onConfirm={() => {
          setConfirmDelete(false);
          void remove();
        }}
        onCancel={() => setConfirmDelete(false)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  boldNote: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', paddingHorizontal: 4 },
  boldNoteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  emptyCard: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    alignItems: 'center',
    padding: 24,
    gap: 8,
  },
  emptyBig: { fontFamily: fonts.bodyBold, fontSize: 16, color: colors.brandInk, textAlign: 'center' },
  emptySub: { fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C', textAlign: 'center' },
  rows: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.card,
    overflow: 'hidden',
  },
  rowBorder: { borderBottomWidth: 1, borderBottomColor: colors.line },
  rowOff: { backgroundColor: '#F8FAFC' }, // purana version: halka bg, opacity nahi
  who: { flex: 1 },
  name: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  sub: { fontFamily: fonts.body, fontSize: 12.5, color: '#45698C', marginTop: 1 },
  price: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: colors.brandInk },
  oldPrice: {
    fontFamily: fonts.bodySemi,
    fontSize: 13,
    color: '#45698C',
    textDecorationLine: 'line-through',
  },
  dropzone: {
    backgroundColor: colors.surface,
    borderWidth: 1.5,
    borderStyle: 'dashed',
    borderColor: colors.lineStrong,
    borderRadius: radius.card,
    padding: 16,
    gap: 9,
    alignItems: 'stretch',
  },
  dropTitle: {
    fontFamily: fonts.bodyBold,
    fontSize: 16,
    color: colors.brandInk,
    textAlign: 'center',
  },
  dropSub: {
    fontFamily: fonts.body,
    fontSize: 13,
    color: '#45698C',
    textAlign: 'center',
    marginTop: -4,
  },
  fieldLabel: { fontFamily: fonts.bodyBold, fontSize: 13, color: colors.brandInk },
  kindRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  kindChip: {
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: '#fff',
    borderRadius: 999,
    minHeight: 36,
    justifyContent: 'center',
    paddingHorizontal: 11,
  },
  kindChipActive: {
    borderWidth: 1,
    borderColor: 'transparent',
    borderRadius: 999,
    minHeight: 36,
    justifyContent: 'center',
    paddingHorizontal: 11,
    shadowColor: colors.brand,
    shadowOpacity: 0.22,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
  },
  chipPressed: { transform: [{ scale: 0.96 }] },
  kindText: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: colors.ink2 },
  kindTextActive: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: '#fff' },
  warnNote: {
    fontFamily: fonts.bodySemi,
    fontSize: 12.5,
    lineHeight: 18,
    color: '#92400E',
    backgroundColor: '#FEF3D8',
    borderRadius: 10,
    padding: 10,
    overflow: 'hidden',
  },
  pickBtn: {
    minHeight: 44,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
  },
  pickText: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandDeep },
  fileName: { fontFamily: fonts.bodySemi, fontSize: 13, color: colors.brandInk },
  fileError: { fontFamily: fonts.bodyBold, fontSize: 13, color: '#DC2626' },
  uploadOuter: {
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
  primaryText: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: '#fff' },
  successText: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: '#15803D' },
  draft: {
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    borderRadius: radius.card,
    padding: 16,
    gap: 12,
  },
  draftHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 10,
    flexWrap: 'wrap',
  },
  draftTitle: { fontFamily: fonts.bodyBold, fontSize: 16.5, color: colors.brandInk },
  draftStats: { flexDirection: 'row', gap: 8 },
  draftStat: {
    flex: 1,
    backgroundColor: colors.bg,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    paddingVertical: 10,
    alignItems: 'center',
    gap: 1,
  },
  draftStatNum: { fontFamily: fonts.bodyBold, fontSize: 17, color: colors.brandInk },
  statChanged: { color: '#B45309' },
  statNew: { color: '#15803D' },
  draftStatLabel: { fontFamily: fonts.bodySemi, fontSize: 11, color: colors.muted },
  oldPriceNote: {
    flexDirection: 'row',
    gap: 8,
    alignItems: 'flex-start',
    backgroundColor: '#FEF3D8',
    borderRadius: 12,
    padding: 11,
  },
  oldPriceText: {
    flex: 1,
    fontFamily: fonts.bodySemi,
    fontSize: 13,
    lineHeight: 18,
    color: '#92400E',
  },
  issuesBox: {
    backgroundColor: '#FDECEC',
    borderWidth: 1,
    borderColor: '#F3C2C2',
    borderRadius: 12,
    padding: 12,
    gap: 7,
  },
  issuesTitle: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: '#7F1D1D' },
  issueRow: { flexDirection: 'row', gap: 8, alignItems: 'flex-start' },
  issueText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 18, color: '#92400E' },
  issueBlock: { color: '#7F1D1D', fontFamily: fonts.bodySemi },
  draftList: {
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    overflow: 'hidden',
  },
  draftRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingVertical: 11,
    paddingHorizontal: 12,
    backgroundColor: '#fff',
  },
  draftPriceCol: { alignItems: 'flex-end' },
  rowEditBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 7,
    paddingHorizontal: 12,
    paddingVertical: 10,
    backgroundColor: colors.surface2,
  },
  rowInput: {
    borderWidth: 1,
    borderColor: colors.lineStrong,
    borderRadius: 10,
    backgroundColor: '#fff',
    paddingHorizontal: 12,
    paddingVertical: 9,
    minHeight: 44,
    fontFamily: fonts.bodyMedium,
    fontSize: 14,
    color: colors.ink2,
  },
  rowInputName: { flex: 1 },
  rowInputPrice: { width: 92 },
  rowSaveBtn: {
    backgroundColor: colors.brand,
    borderRadius: 10,
    minHeight: 44,
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 13,
  },
  rowSaveText: { fontFamily: fonts.bodyBold, fontSize: 14, color: '#fff' },
  rollbackText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.accentDeep },
  diffChip: {
    backgroundColor: colors.surface2,
    borderRadius: 999,
    paddingVertical: 3,
    paddingHorizontal: 9,
    minWidth: 52,
    alignItems: 'center',
  },
  diffUp: { backgroundColor: '#FDECEC' },
  diffDown: { backgroundColor: '#E7F6EC' },
  diffNew: { backgroundColor: '#E0F2FE' },
  diffText: { fontFamily: fonts.bodyBold, fontSize: 11.5, color: '#45698C' },
  diffTextUp: { color: '#DC2626' },
  diffTextDown: { color: '#15803D' },
  diffTextNew: { color: colors.brandDeep },
  blockedText: {
    fontFamily: fonts.bodyBold,
    fontSize: 13,
    lineHeight: 18,
    color: '#DC2626',
  },
  discardBtn: {
    minHeight: 43,
    paddingVertical: 9,
    paddingHorizontal: 13,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: '#F3C2C2',
    backgroundColor: '#fff',
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    overflow: 'hidden',
  },
  discardText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: '#DC2626' },
  docRow: { flexDirection: 'row', alignItems: 'center', gap: 11, padding: 14 },
  iconBox: {
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: colors.surface2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  processingRow: { flexDirection: 'row', alignItems: 'center', gap: 7, marginTop: 5 },
  processingText: { fontFamily: fonts.bodySemi, fontSize: 12.5, color: colors.brandDeep },
  testLink: { marginTop: 5, minHeight: 44, justifyContent: 'center' },
  testLinkText: { fontFamily: fonts.bodyBold, fontSize: 13, color: colors.brand },
  deleteBtn: {
    width: 44,
    height: 44,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  pressed: { backgroundColor: '#FDECEC' },
});
