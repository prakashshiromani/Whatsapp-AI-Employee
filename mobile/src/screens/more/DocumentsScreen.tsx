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
  { value: 'price_list', label: 'Price list' },
  { value: 'faq', label: 'FAQ' },
  { value: 'policy', label: 'Policy' },
  { value: 'menu', label: 'Menu' },
] as const;

type DocKind = (typeof KINDS)[number]['value'];

function docName(d: DocumentItem): string {
  return d.filename ?? d.name ?? 'Document';
}
function kindLabel(d: DocumentItem): string {
  if (d.kind_label) return d.kind_label;
  const found = KINDS.find((k) => k.value === d.kind);
  return found?.label ?? d.kind ?? 'Document';
}
function isProcessing(d: DocumentItem): boolean {
  const s = (d.status ?? '').toLowerCase();
  return !!d.processing || s === 'processing' || s === 'reading' || s === 'pending' || s === 'queued';
}
function statusBadge(d: DocumentItem): { kind: BadgeKind; label: string } {
  const s = (d.status ?? '').toLowerCase();
  if (d.status_label) {
    const kind: BadgeKind =
      s === 'indexed' || s === 'ready'
        ? 'ok'
        : s === 'failed' || s === 'error'
          ? 'bad'
          : isProcessing(d)
            ? 'warm'
            : 'cold';
    return { kind, label: d.status_label };
  }
  if (s === 'indexed' || s === 'ready') return { kind: 'ok', label: 'Ready' };
  if (s === 'failed' || s === 'error') return { kind: 'bad', label: 'Failed' };
  if (s === 'superseded') return { kind: 'cold', label: 'Old version' };
  if (isProcessing(d)) return { kind: 'warm', label: 'Reading' };
  return { kind: 'info', label: d.status ?? 'Uploaded' };
}

export function DocumentsScreen({
  onOpenTestChat,
}: {
  onOpenTestChat?: () => void;
}) {
  const { t } = useI18n();
  const { state } = useSession();
  const isOwner = !(state.status === 'signedIn' && state.user?.role === 'staff');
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
  const items = q.data?.items ?? q.data?.documents ?? [];
  const live = items.filter((d) => d.status !== 'superseded');
  const old = items.filter((d) => d.status === 'superseded');
  // Draft upar wale field me ya kisi document ke andar — dono chalega.
  const draft =
    q.data?.draft ?? items.find((d) => d.draft)?.draft ?? null;

  return (
    <ScreenScroll refreshing={q.isRefetching} onRefresh={() => void q.refetch()}>
      <PageTitle
        title={t('more.documents')}
        sub="The AI answers from these documents"
      />
      {isOwner ? (
        <UploadCard />
      ) : (
        <BoldNote>Only the <Text style={styles.bold}>owner</Text> can upload documents. Uploaded documents are shown below.</BoldNote>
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
            Add a price list PDF and a price draft is created —{' '}
            <Text style={styles.bold}>prices go live only when you Confirm</Text>.
            FAQ/policy PDFs are read by the AI and used in replies.
          </Text>
        </View>
      ) : null}
      {live.length ? (
        <View>
          <SectionHead title={`Uploaded documents (${live.length})`} />
          <View style={styles.rows}>
            {live.map((d, i) => (
              <FxSlide key={d.id} index={i}>
                <DocRow
                  doc={d}
                  isOwner={isOwner}
                  last={i === live.length - 1}
                  onOpenTestChat={onOpenTestChat}
                />
              </FxSlide>
            ))}
          </View>
        </View>
      ) : null}
      {old.length ? (
        <View>
          <SectionHead title="Old versions" />
          <View style={styles.rows}>
            {old.map((d, i) => (
              <FxSlide key={d.id} index={i}>
                <DocRow
                  doc={d}
                  isOwner={isOwner}
                  last={i === old.length - 1}
                  onOpenTestChat={onOpenTestChat}
                />
              </FxSlide>
            ))}
          </View>
        </View>
      ) : null}
      <BoldNote icon="shield-checkmark-outline">
        Prices always come from the{' '}
        <Text style={styles.bold}>Services &amp; Price table</Text> — a PDF only
        creates a draft; <Text style={styles.bold}>prices never change without your Confirm</Text>.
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
        setFileError('This is not a PDF — choose a PDF file');
        return;
      }
      if (asset.size && asset.size > 10 * 1024 * 1024) {
        setPicked(null);
        setFileError(
          `File is ${(asset.size / (1024 * 1024)).toFixed(1)} MB — up to 10 MB works`,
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
      setFileError('Could not open the file picker. Please try again.');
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
      showToast('Document uploaded — the AI is reading it', 'success');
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
      <Text style={styles.dropTitle}>Add a price list or policy PDF here</Text>
      <Text style={styles.dropSub}>PDF · up to 10 MB</Text>

      <Text style={styles.fieldLabel}>Document type</Text>
      <View style={styles.kindRow}>
        {KINDS.map((k) => {
          const activeKind = kind === k.value;
          return (
            <Pressable
              key={k.value}
              onPress={() => setKind(k.value)}
              disabled={busy}
              accessibilityRole="button"
              accessibilityLabel={k.label}
              accessibilityState={{ selected: activeKind }}
              style={({ pressed }) => [pressed && styles.chipPressed]}
            >
              {activeKind ? (
                <Gradient colors={GRADIENTS.chip} style={styles.kindChipActive}>
                  <Text style={styles.kindTextActive}>{k.label}</Text>
                </Gradient>
              ) : (
                <View style={styles.kindChip}>
                  <Text style={styles.kindText}>{k.label}</Text>
                </View>
              )}
            </Pressable>
          );
        })}
      </View>
      {kind === 'price_list' ? (
        <Text style={styles.warnNote}>
          A price list PDF creates a price draft —{' '}
          <Text style={styles.bold}>prices change only when you Confirm</Text>;
          until then the bot quotes the <Text style={styles.bold}>old price</Text>
        </Text>
      ) : null}

      <FxButton
        variant="magnetic"
        disabled={busy}
        onPress={() => void pick()}
        accessibilityLabel="Choose PDF"
        style={styles.pickBtn}
      >
        <Ionicons name="document-text-outline" size={19} color={colors.brandDeep} />
        <Text style={styles.pickText}>Choose PDF</Text>
      </FxButton>
      {picked ? (
        <Text style={styles.fileName}>
          Chosen: {picked.name}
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
        accessibilityLabel="Upload"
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
            <Text style={styles.primaryText}>Uploading…</Text>
          </>
        }
        successContent={
          <>
            <Ionicons name="checkmark-circle" size={20} color="#15803D" />
            <Text style={styles.successText}>Uploaded</Text>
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
  const canConfirm = draft.can_confirm !== false;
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
    if (lock.current || !canConfirm) return;
    lock.current = true;
    setConfirmState('busy');
    try {
      await apiRequest('/documents/draft/confirm', { method: 'POST', body: {} });
      setConfirmState('success');
      showToast('New prices are live', 'success');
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
    if (lock.current) return;
    lock.current = true;
    setDiscardState('busy');
    try {
      await apiRequest('/documents/draft/discard', { method: 'POST', body: {} });
      setDiscardState('success');
      showToast('Draft discarded — prices unchanged');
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
    if (lock.current) return;
    lock.current = true;
    setRollbackState('busy');
    try {
      await apiRequest('/documents/draft/rollback', { method: 'POST', body: {} });
      setRollbackState('success');
      showToast('Old prices are back', 'success');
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
      showToast('Draft row updated', 'success');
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
      showToast('Draft row removed');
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
        <Text style={styles.draftTitle}>Price draft — please check</Text>
        <Badge
          kind={confirmed ? 'ok' : 'warm'}
          label={confirmed ? 'New prices are live' : 'Waiting for Confirm'}
        />
      </View>

      {summary && !confirmed ? (
        <View style={styles.draftStats}>
          <View style={styles.draftStat}>
            <Text style={styles.draftStatNum}>{summary.total ?? rows.length}</Text>
            <Text style={styles.draftStatLabel}>Services</Text>
          </View>
          <View style={styles.draftStat}>
            <Text style={[styles.draftStatNum, styles.statChanged]}>
              {summary.changed ?? 0}
            </Text>
            <Text style={styles.draftStatLabel}>Changed</Text>
          </View>
          <View style={styles.draftStat}>
            <Text style={[styles.draftStatNum, styles.statNew]}>
              {summary.new ?? 0}
            </Text>
            <Text style={styles.draftStatLabel}>New</Text>
          </View>
          <View style={styles.draftStat}>
            <Text style={styles.draftStatNum}>{summary.net_label ?? '₹0'}</Text>
            <Text style={styles.draftStatLabel}>Net change</Text>
          </View>
        </View>
      ) : null}

      {!confirmed ? (
        <View style={styles.oldPriceNote}>
          <Ionicons name="information-circle-outline" size={17} color="#B45309" />
          <Text style={styles.oldPriceText}>
            Before Confirm the bot still quotes the{' '}
            <Text style={styles.bold}>old price</Text> —{' '}
            <Text style={styles.bold}>draft prices never reach customers</Text>
          </Text>
        </View>
      ) : null}

      {issues.length ? (
        <View style={styles.issuesBox}>
          <Text style={styles.issuesTitle}>Please note</Text>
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
                        ? `Live as: ${row.live_name}`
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
                      accessibilityLabel={`Edit ${row.name ?? 'draft row'}`}
                      hitSlop={8}
                    >
                      <Ionicons name="pencil-outline" size={18} color={colors.accentDeep} />
                    </Pressable>
                    <Pressable
                      onPress={() => setDeleteRow(row)}
                      disabled={busy}
                      accessibilityRole="button"
                      accessibilityLabel={`Remove ${row.name ?? 'draft row'}`}
                      hitSlop={8}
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
                    placeholder="Service name"
                    accessibilityLabel="Draft service name"
                    style={[styles.rowInput, styles.rowInputName]}
                  />
                  <TextInput
                    value={editPrice}
                    onChangeText={setEditPrice}
                    placeholder="Price ₹"
                    keyboardType="numeric"
                    accessibilityLabel="Draft price"
                    style={[styles.rowInput, styles.rowInputPrice]}
                  />
                  <Pressable
                    onPress={() => void saveRow(row)}
                    disabled={busy}
                    accessibilityRole="button"
                    accessibilityLabel="Save draft row"
                    style={styles.rowSaveBtn}
                  >
                    <Text style={styles.rowSaveText}>{rowBusy === String(row.id) ? '…' : 'Save'}</Text>
                  </Pressable>
                  <Pressable
                    onPress={() => setEditRow(null)}
                    disabled={busy}
                    accessibilityRole="button"
                    accessibilityLabel="Cancel edit"
                    hitSlop={8}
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
            accessibilityLabel="Confirm — prices live"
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
                <Text style={styles.primaryText}>Confirm — prices live</Text>
              </>
            }
            successContent={
              <>
                <Ionicons name="checkmark-circle" size={20} color="#15803D" />
                <Text style={styles.successText}>New prices are live</Text>
              </>
            }
          >
            <Ionicons name="checkmark" size={19} color="#fff" />
            <Text style={styles.primaryText}>Confirm — prices live</Text>
          </FxButton>
          {!canConfirm ? (
            <Text style={styles.blockedText} accessibilityRole="alert">
              Fix the red problems above or remove those rows — only then can
              you Confirm
            </Text>
          ) : null}
          <FxButton
            variant="reject"
            state={discardState}
            disabled={busy && discardState === 'idle'}
            onPress={() => setConfirmDiscard(true)}
            accessibilityLabel="Discard draft"
            rippleColor="rgba(220,38,38,0.16)"
            successColor="#FDECEC"
            style={styles.discardBtn}
            busyContent={
              <>
                <ActivityIndicator size="small" color="#DC2626" />
                <Text style={styles.discardText}>Discard draft</Text>
              </>
            }
            successContent={
              <>
                <Ionicons name="close-circle" size={20} color="#DC2626" />
                <Text style={styles.discardText}>Discarded</Text>
              </>
            }
          >
            <Text style={styles.discardText}>Discard draft</Text>
          </FxButton>
          <ConfirmPopup
            visible={confirmDiscard}
            title="Sure?"
            message="Discard this draft? Prices will not change; the bot keeps quoting the old price."
            confirmLabel="Yes, sure"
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
            accessibilityLabel="Rollback to old prices"
            style={styles.discardBtn}
            busyContent={
              <>
                <ActivityIndicator size="small" color={colors.accentDeep} />
                <Text style={styles.rollbackText}>Rollback</Text>
              </>
            }
            successContent={
              <>
                <Ionicons name="checkmark-circle" size={20} color="#15803D" />
                <Text style={styles.successText}>Old prices are back</Text>
              </>
            }
          >
            <Ionicons name="arrow-undo-outline" size={18} color={colors.accentDeep} />
            <Text style={styles.rollbackText}>Rollback to old prices</Text>
          </FxButton>
        </>
      ) : null}
      <ConfirmPopup
        visible={deleteRow !== null}
        title="Sure?"
        message={`Remove this draft row? ${deleteRow?.name ?? ''}`}
        confirmLabel="Yes, sure"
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
  const badge = statusBadge(doc);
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
      showToast('Document removed. The AI will no longer answer from it');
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
          {kindLabel(doc)}
          {when ? ` · ${when}` : ''}
          {size ? ` · ${(size / (1024 * 1024)).toFixed(1)} MB` : ''}
        </Text>
        {doc.chunk_count ? (
          <Text style={styles.sub}>The AI read it in {doc.chunk_count} parts</Text>
        ) : null}
        {processing ? (
          <View style={styles.processingRow}>
            <ActivityIndicator size="small" color={colors.brand} />
            <Text style={styles.processingText}>Reading…</Text>
          </View>
        ) : null}
        {(doc.status === 'indexed' || doc.status === 'ready') && onOpenTestChat ? (
          <Pressable
            onPress={onOpenTestChat}
            accessibilityRole="button"
            accessibilityLabel="Try in Test Chat"
            hitSlop={8}
            style={styles.testLink}
          >
            <Text style={styles.testLinkText}>Try in Test Chat ›</Text>
          </Pressable>
        ) : null}
      </View>
      <Badge kind={badge.kind} label={badge.label} />
      {isOwner ? (
        <Pressable
          onPress={() => setConfirmDelete(true)}
          disabled={deleting}
          accessibilityRole="button"
          accessibilityLabel={`Remove ${docName(doc)}`}
          hitSlop={6}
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
        title="Sure?"
        message="Remove this document? The AI will stop answering from it."
        confirmLabel="Yes, sure"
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
    minHeight: 40,
    justifyContent: 'center',
    paddingHorizontal: 14,
  },
  kindChipActive: {
    borderWidth: 1,
    borderColor: 'transparent',
    borderRadius: 999,
    minHeight: 40,
    justifyContent: 'center',
    paddingHorizontal: 14,
    shadowColor: colors.brand,
    shadowOpacity: 0.22,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
  },
  chipPressed: { transform: [{ scale: 0.96 }] },
  kindText: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: colors.ink2 },
  kindTextActive: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: '#fff' },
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
    minHeight: 50,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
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
    minHeight: 52,
    borderRadius: 14,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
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
    gap: 8,
    paddingHorizontal: 12,
    paddingVertical: 10,
    backgroundColor: colors.surface2,
  },
  rowInput: {
    borderWidth: 1,
    borderColor: colors.lineStrong,
    borderRadius: 10,
    backgroundColor: '#fff',
    paddingHorizontal: 10,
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
    paddingHorizontal: 16,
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
    minHeight: 48,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: '#F3C2C2',
    backgroundColor: '#fff',
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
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
  testLink: { marginTop: 5, minHeight: 28, justifyContent: 'center' },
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
