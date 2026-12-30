// Mobile API client — Step 0 spec ke hisaab se.
// Jawab format: success {ok:true,data:{...}},
// error {ok:false,error:{code,message}}.
// token_expired par chupke se refresh, token_invalid par login screen
// (Step 2 me session state se judega; yahan sirf error phenka jata hai).
import * as SecureStore from 'expo-secure-store';

import { MOBILE_API } from '../config';

export type ApiErrorCode =
  | 'invalid_credentials'
  | 'token_expired'
  | 'token_invalid'
  | 'rate_limited'
  | 'forbidden'
  | 'not_found'
  | 'validation_error'
  | 'validation'
  | 'username_taken'
  | 'server_error'
  | 'network_error'
  | 'timeout'
  | 'unauthorized'
  | 'conflict'
  | 'undo_expired'
  | 'slot_taken'
  | 'past_date'
  | 'horizon_exceeded'
  | 'closed_day'
  | 'staff_break'
  | 'outside_hours'
  | 'reschedule_failed'
  | 'high_discount_confirm_required'
  | 'sane_warning'
  | 'duplicate_service'
  | 'closed_day_has_bookings'
  | 'staff_has_bookings'
  | 'weekday_has_bookings';

export class ApiError extends Error {
  code: ApiErrorCode;
  status: number;
  retry_after_seconds?: number;
  constructor(code: ApiErrorCode, message: string, status: number, retryAfter?: number) {
    super(message);
    this.code = code;
    this.status = status;
    this.retry_after_seconds = retryAfter;
  }
}

export interface UserInfo {
  id: number;
  username: string;
  role: 'owner' | 'staff';
  ui_language?: string;
}

export interface BusinessInfo {
  id: number;
  name: string;
  type: string;
  // Backend contract (audit-fix): /me ya home payload me ye aayenge;
  // na aaye to app surakshit fallback rakhta hai, jhooth nahi bolta.
  business_type?: string;
  timezone?: string;
  ui_language?: string;
  whatsapp_connected?: boolean;
  ai_active?: boolean;
  onboarding_status?: string;
  has_logo?: boolean;
  // "/logo?v=<hash>" — MOBILE_API ke hisaab se, hash badalte hi
  // naya logo dikhta hai, purana cache nahi atkega.
  logo_url?: string;
}

// Logo image app khud Authorization ke saath laakar data URI bana
// kar deta hai. Wajah asal phone proof se mili (28 Dec): logo upload
// ho gaya, lekin Image ko sirf URL + header dene par logo kahin dikha
// nahi. Ab bytes pehle yahin verified aate hain (token expire ho to
// ek refresh + dobara try), phir Image ko taiyaar image milti hai.
// Token yahin rehta hai, log/cache me kabhi nahi; cache me sirf
// logo ki data URI hai, hash wala URL badalte hi nayi image aayegi.
const logoDataCache = new Map<string, string>();

function bytesToBase64(bytes: Uint8Array): string {
  const chars =
    'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
  let out = '';
  for (let i = 0; i < bytes.length; i += 3) {
    const a = bytes[i];
    const b = i + 1 < bytes.length ? bytes[i + 1] : 0;
    const c = i + 2 < bytes.length ? bytes[i + 2] : 0;
    out += chars[a >> 2];
    out += chars[((a & 3) << 4) | (b >> 4)];
    out += i + 1 < bytes.length ? chars[((b & 15) << 2) | (c >> 6)] : '=';
    out += i + 2 < bytes.length ? chars[c & 63] : '=';
  }
  return out;
}

export async function logoImageSource(
  logoUrl: string,
): Promise<{ uri: string } | null> {
  if (!logoUrl) return null;
  const cached = logoDataCache.get(logoUrl);
  if (cached) return { uri: cached };
  const url = logoUrl.startsWith('http') ? logoUrl : `${MOBILE_API}${logoUrl}`;
  const fetchLogo = async (token: string | null) => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 20000);
    try {
      return await fetch(url, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        signal: ctrl.signal,
      });
    } finally {
      clearTimeout(timer);
    }
  };
  let res = await fetchLogo(await getAccess());
  if (res.status === 401) {
    try {
      const pair = await refreshTokens();
      res = await fetchLogo(pair.access_token);
    } catch {
      return null;
    }
  }
  if (!res.ok) return null;
  const mime =
    res.headers.get('content-type')?.split(';')[0]?.trim() || 'image/png';
  const bytes = new Uint8Array(await res.arrayBuffer());
  if (!bytes.length) return null;
  const uri = `data:${mime};base64,${bytesToBase64(bytes)}`;
  logoDataCache.set(logoUrl, uri);
  return { uri };
}

export interface SessionMeta {
  business_type?: string;
  timezone?: string;
  ui_language?: string;
  whatsapp_connected?: boolean;
  ai_active?: boolean;
}

export interface TokenPair extends SessionMeta {
  access_token: string;
  refresh_token: string;
  access_expires_in: number;
  refresh_expires_at: string;
  user: UserInfo;
  business: BusinessInfo;
}

// Session gaya (token_invalid) to app ko khabar — session state login
// screen dikhayega. Login/refresh ki apni galti par ye nahi chalega.
let authLostHandler: (() => void) | null = null;
export function setAuthLostHandler(fn: (() => void) | null): void {
  authLostHandler = fn;
}

const ACCESS_KEY = 'm7.access_token';
const REFRESH_KEY = 'm7.refresh_token';

// Token phone ke secure storage me rahenge, AsyncStorage me kabhi nahi.
export async function saveTokens(pair: TokenPair): Promise<void> {
  await SecureStore.setItemAsync(ACCESS_KEY, pair.access_token);
  await SecureStore.setItemAsync(REFRESH_KEY, pair.refresh_token);
}

export async function clearTokens(): Promise<void> {
  await SecureStore.deleteItemAsync(ACCESS_KEY);
  await SecureStore.deleteItemAsync(REFRESH_KEY);
}

async function getAccess(): Promise<string | null> {
  return SecureStore.getItemAsync(ACCESS_KEY);
}

async function getRefresh(): Promise<string | null> {
  return SecureStore.getItemAsync(REFRESH_KEY);
}

export async function hasSession(): Promise<boolean> {
  return (await getRefresh()) !== null;
}

type Json = Record<string, unknown>;

async function parseBody(res: Response): Promise<Json> {
  try {
    return (await res.json()) as Json;
  } catch {
    return {};
  }
}

function toApiError(status: number, body: Json): ApiError {
  const err = (body.error ?? {}) as {
    code?: string; message?: string;
    retry_after?: number; retry_after_seconds?: number;
  };
  const code = (err.code ?? 'server_error') as ApiErrorCode;
  return new ApiError(
    code,
    err.message ?? 'Something went wrong. Please try again.',
    status,
    err.retry_after_seconds ?? err.retry_after,
  );
}

async function rawRequest(
  path: string,
  init: {
    method?: string; body?: unknown; token?: string | null;
    headers?: Record<string, string>; signal?: AbortSignal;
  } = {},
): Promise<Json> {
  let res: Response;
  // Har request par timeout (audit 14) — Render cold start par
  // screen/button hamesha atke nahi; 45s ke baad saaf error.
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 45000);
  if (init.signal) {
    if (init.signal.aborted) ctrl.abort();
    else init.signal.addEventListener('abort', () => ctrl.abort(), { once: true });
  }
  try {
    res = await fetch(`${MOBILE_API}${path}`, {
      method: init.method ?? 'GET',
      headers: {
        'Content-Type': 'application/json',
        ...(init.token ? { Authorization: `Bearer ${init.token}` } : {}),
        ...(init.headers ?? {}),
      },
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      signal: ctrl.signal,
    });
  } catch (err) {
    // Net band / server so raha hai — screen cache dikhayegi (Step 3).
    const why = err instanceof Error ? err.message : String(err);
    const timedOut =
      (err instanceof Error && err.name === 'AbortError') || ctrl.signal.aborted;
    throw new ApiError(
      timedOut ? 'timeout' : 'network_error',
      timedOut ? 'Request timeout' : `Network error: ${why}`,
      0,
    );
  } finally {
    clearTimeout(timer);
  }
  const body = await parseBody(res);
  if (!res.ok || body.ok !== true) throw toApiError(res.status, body);
  // Aam shape {ok:true,data:{...}} hai. Kuch naye endpoint (Help
  // Bot) {ok:true,reply:...} flat bhi bhej sakte hain — data na ho
  // to ok ke alawa wala hissa hi jawab hai, dono shape chalenge.
  if (body.data !== undefined) return body.data as Json;
  const { ok: _ok, ...rest } = body;
  return rest as Json;
}

// Refresh ek samay par ek hi chalega — kai request ek saath expire hon
// to sab wahi ek refresh ka intezaar karengi, rotation nahi todega.
let refreshInFlight: Promise<TokenPair> | null = null;

export async function refreshTokens(): Promise<TokenPair> {
  if (refreshInFlight) return refreshInFlight;
  refreshInFlight = (async () => {
    const refresh = await getRefresh();
    if (!refresh) {
      throw new ApiError('token_invalid', 'Please log in again.', 401);
    }
    const data = await rawRequest('/auth/refresh', {
      method: 'POST',
      body: { refresh_token: refresh },
    });
    const pair = data as unknown as TokenPair;
    await saveTokens(pair);
    return pair;
  })();
  try {
    return await refreshInFlight;
  } catch (e) {
    // Sirf token_invalid par session gaya mana jayega. Net band ho to
    // token rakha rahega, warna har net glitch par logout ho jayega.
    if (e instanceof ApiError && e.code === 'token_invalid') {
      await clearTokens();
    }
    throw e;
  } finally {
    refreshInFlight = null;
  }
}

// Auth wala request: access token lagao, token_expired aaye to ek baar
// refresh karke wahi request dobara chalao.
export async function apiRequest<T>(
  path: string,
  init: {
    method?: string; body?: unknown;
    headers?: Record<string, string>; signal?: AbortSignal;
  } = {},
): Promise<T> {
  const token = await getAccess();
  try {
    return (await rawRequest(path, { ...init, token })) as T;
  } catch (e) {
    if (e instanceof ApiError && e.code === 'token_expired') {
      try {
        const pair = await refreshTokens();
        return (await rawRequest(path, { ...init, token: pair.access_token })) as T;
      } catch (e2) {
        if (e2 instanceof ApiError && e2.code === 'token_invalid') {
          authLostHandler?.();
        }
        throw e2;
      }
    }
    if (e instanceof ApiError && e.code === 'token_invalid') {
      await clearTokens();
      authLostHandler?.();
    }
    throw e;
  }
}

// Multipart upload (Documents PDF, Settings logo, ek-PDF onboarding)
// — wahi token, wahi token_expired par ek refresh + dobara try.
// FormData dobara banana padta hai isliye factory milti hai.
//
// Upload fetch se NAHI, XMLHttpRequest se jata hai. Wajah asal phone
// proof se mili (28 Dec): Expo fetch file ko Blob bana kar bhejta tha
// aur server tak asal PNG bytes pahunche hi nahi — backend ne magic
// bytes check karke sahi PNG ko bhi "Sirf PNG, JPG ya WebP" bolkar
// rok diya. RN ka native networking {uri,name,type} part ko seedha
// file se padhkar multipart banata hai, beech me Blob copy nahi hai,
// isliye bytes hu-bahu jate hain. Expo fetch ye uri part leta nahi
// ("Unsupported FormDataPart implementation"), isliye XHR lazmi hai.
export async function appendFilePart(
  form: FormData,
  field: string,
  file: { uri: string; name: string; mimeType?: string | null },
  fallbackType: string,
): Promise<void> {
  form.append(field, {
    uri: file.uri,
    name: file.name,
    type: file.mimeType ?? fallbackType,
  } as unknown as Blob);
}

export async function apiUpload<T>(
  path: string,
  makeForm: () => FormData | Promise<FormData>,
  timeoutMs = 60000,
  opts?: { idempotencyKey?: string; signal?: AbortSignal },
): Promise<T> {
  const send = async (token: string | null): Promise<Json> => {
    const form = await makeForm();
    return new Promise<Json>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      // Timeout asal me set karo — pehle sirf ontimeout handler tha,
      // xhr.timeout kabhi set nahi hua, isliye server atke to
      // spinner hamesha ghumta rehta tha (mic dictation bug).
      xhr.timeout = timeoutMs;
      xhr.open('POST', `${MOBILE_API}${path}`);
      if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      if (opts?.idempotencyKey) {
        xhr.setRequestHeader('X-Idempotency-Key', opts.idempotencyKey);
      }
      if (opts?.signal) {
        if (opts.signal.aborted) xhr.abort();
        else opts.signal.addEventListener('abort', () => xhr.abort(), { once: true });
      }
      xhr.onload = () => {
        let body: Json = {};
        try {
          body = JSON.parse(xhr.responseText) as Json;
        } catch {
          body = {};
        }
        if (xhr.status < 200 || xhr.status >= 300 || body.ok !== true) {
          reject(toApiError(xhr.status, body));
          return;
        }
        if (body.data !== undefined) {
          resolve(body.data as Json);
          return;
        }
        const { ok: _ok, ...rest } = body;
        resolve(rest as Json);
      };
      xhr.onerror = () => {
        reject(
          new ApiError(
            'network_error',
            'Upload network error: connection failed',
            0,
          ),
        );
      };
      xhr.ontimeout = () => {
        reject(
          new ApiError('timeout', 'Upload timeout', 0),
        );
      };
      xhr.send(form);
    });
  };
  try {
    return (await send(await getAccess())) as T;
  } catch (e) {
    if (e instanceof ApiError && e.code === 'token_expired') {
      const pair = await refreshTokens();
      return (await send(pair.access_token)) as T;
    }
    if (e instanceof ApiError && e.code === 'token_invalid') {
      await clearTokens();
      authLostHandler?.();
    }
    throw e;
  }
}

export async function login(
  username: string,
  password: string,
  deviceName?: string,
): Promise<TokenPair> {
  const data = await rawRequest('/auth/login', {
    method: 'POST',
    body: { username, password, device_name: deviceName },
  });
  const pair = data as unknown as TokenPair;
  await saveTokens(pair);
  return pair;
}

// Naya setup app ke andar hi (Prakash, 27 Dec 2026) — website
// redirect band. Backend contract: POST /auth/signup
// {business_name, username, password, password2, device_name?},
// success par login jaisa token pair, error {code,message} jisme
// code validation/username_taken/rate_limited aur message asal wajah.
export async function signup(
  businessName: string,
  username: string,
  password: string,
  password2: string,
  deviceName?: string,
): Promise<TokenPair> {
  const data = await rawRequest('/auth/signup', {
    method: 'POST',
    body: {
      business_name: businessName,
      username,
      password,
      password2,
      device_name: deviceName,
    },
  });
  const pair = data as unknown as TokenPair;
  await saveTokens(pair);
  return pair;
}

export async function logout(): Promise<void> {
  const token = await getAccess();
  const refresh = await getRefresh();
  try {
    await rawRequest('/auth/logout', {
      method: 'POST',
      token,
      body: refresh ? { refresh_token: refresh } : {},
    });
  } finally {
    // Server jawab de ya na de, phone se token hamesha saaf hoga.
    await clearTokens();
  }
}

// Read endpoints — Step 3 screens inhi ko cache ke saath bulati hain.
// Shape backend app/api/mobile.py se hu-bahu hai.
export interface BookingItem {
  id: number;
  customer_name: string;
  customer_phone: string | null;
  service_name: string;
  staff_name: string | null;
  starts_at: string;
  ends_at: string;
  status: 'confirmed' | 'cancelled' | 'completed' | 'no_show';
  price_inr: number;
  discount_inr: number;
  created_at?: string;
  updated_at?: string;
  reminder?: {
    status: string | null;
    last_error: string | null;
    enabled: boolean;
    lead_hours: number;
  };
}

export interface HomeData {
  date: string;
  timezone?: string;
  business_type?: string;
  ui_language?: string;
  whatsapp_connected?: boolean;
  ai_active?: boolean;
  today: {
    bookings_count: number;
    cancelled_today: number;
    collection_inr: number;
    week_collection_inr?: number;
    bookings_delta_vs_yesterday?: number;
    docs_ready?: number;
    docs_processing?: number;
    docs_stuck?: boolean;
    failed_jobs?: number;
    ai_cost_today_inr?: number;
    ai_cost_7d_inr?: number;
    conversations_today?: number;
    per_conversation_inr?: number;
    pending_approvals: number;
    open_handoffs: number;
    hot_leads: number;
  };
  today_bookings?: BookingItem[];
  week_chart?: { date: string; amount_inr: number; is_today: boolean }[];
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface ApprovalItem {
  id: number;
  status: string;
  type: string | null;
  customer_name: string;
  service_name: string | null;
  discount_inr: number | null;
  list_price_inr: number | null;
  final_price_inr: number | null;
  customer_message: string | null;
  starts_at: string | null;
  expires_at: string | null;
  created_at: string;
  // Web approvals card wala sach; purane live backend par na ho to
  // warn/checkbox bas nahi dikhega, crash nahi.
  pct_off?: number | null;
  high_discount?: boolean;
  is_injection?: boolean;
  limit_inr?: number;
  limit_over?: number | null;
  visit_count?: number;
  last_visit_at?: string | null;
  attempts?: number | null;
  superseded_from?: number | null;
  amount_inr?: number | null;
  detail?: string | null;
}

export interface DecidedApproval {
  id: number;
  status: string; // approved | rejected | expired | withdrawn
  type: string | null;
  is_injection?: boolean;
  customer_name: string;
  service_name: string | null;
  discount_inr: number | null;
  list_price_inr: number | null;
  final_price_inr: number | null;
  decided_at: string | null;
  created_at: string;
}

export interface LeadItem {
  id: number;
  customer_name: string;
  customer_phone: string | null;
  interest: string;
  score: 'hot' | 'warm' | 'cold';
  score_num: number;
  stage: string;
  created_at: string;
}

export interface OrderItemRow {
  id: number;
  customer_name: string;
  customer_phone: string;
  items_text: string;
  total_inr: number;
  status: string;
  created_at: string;
}

export interface LeadsData extends Page<LeadItem> {
  orders: OrderItemRow[];
  hot_count: number;
}

export interface NotificationItem {
  id: number;
  type: string;
  title: string;
  body: string;
  link: string;
  unread: boolean;
  created_at: string;
}

export interface NotificationsData extends Page<NotificationItem> {
  unread_count: number;
}

// Ek-PDF draft ka shape — POST /setup/business-pdf ka jawab.
export interface SetupDraft {
  business: {
    name: string;
    type: string;
    audience: string;
    phone: string;
    address: string;
  };
  services: { _uid?: string; name: string; price: number; duration_min: number }[];
  staff: {
    _uid?: string;
    name: string;
    services: string[];
    start: string;
    end: string;
    break_start: string | null;
    break_end: string | null;
    weekly_off: string | string[] | null;
  }[];
  hours: Record<string, [string, string] | null>;
  closed_dates: { _uid?: string; date: string; label: string }[];
  faqs: { _uid?: string; q: string; a: string; answer?: string }[];
  warnings: string[];
  removed_services?: (string | { name?: string })[];
  profile_changes?: HelpBotChange[] | Record<string, unknown>;
  audience_change?: HelpBotChange | { old?: unknown; new?: unknown } | string | null;
  can_confirm?: boolean;
}

// Help Bot (Step 7) — owner app ke andar bolkar change karwaye ya
// sawaal poochhe. Bot seedha change nahi karta: pehle draft card,
// owner ke Haan par hi confirm endpoint change lagata hai, phir
// Undo ka raasta rehta hai. business_id server session se leta hai,
// client kabhi nahi bhejta.
export interface HelpBotChange {
  label: string;
  old: string | number | null;
  new: string | number | null;
}

export interface HelpBotDraft {
  id: number | string;
  title: string;
  changes: HelpBotChange[];
  status?: string;
  warnings?: string[];
  expires_at?: string;
  // Backend contract (audit-fix): draft card me ye bhi dikhenge —
  // hatne wali services, profile/audience badlav, FAQ jawab.
  removed_services?: (string | { name?: string })[];
  profile_changes?: HelpBotChange[] | Record<string, unknown>;
  audience_change?: HelpBotChange | { old?: unknown; new?: unknown } | string | null;
  faqs?: { q?: string; question?: string; a?: string; answer?: string }[];
}

export interface HelpBotReply {
  reply: string;
  kind: 'answer' | 'draft' | 'clarify' | 'unsupported' | 'rejected';
  draft: HelpBotDraft | null;
  transcript?: string;
  warnings?: string[];
  change_id?: number | string;
  can_undo?: boolean;
}

export interface HelpBotCallOpts {
  idempotencyKey?: string;
  signal?: AbortSignal;
}

const hbHeaders = (opts?: HelpBotCallOpts): Record<string, string> =>
  opts?.idempotencyKey
    ? { 'X-Idempotency-Key': opts.idempotencyKey }
    : {};

export interface HelpBotQaItem {
  q: string;
  a: string;
}

export const api = {
  me: () => apiRequest<{ user: UserInfo; business: BusinessInfo } & SessionMeta>('/me'),
  home: () => apiRequest<HomeData>('/home'),
  bookings: (date?: string, status?: string, limit = 50, offset = 0) => {
    const q = new URLSearchParams();
    if (date) q.set('date', date);
    if (status) q.set('status', status);
    q.set('limit', String(limit));
    q.set('offset', String(offset));
    const s = q.toString();
    return apiRequest<
      Page<BookingItem> & {
        date: string;
        // Aaj se 7 din ke chip count; purane live backend par ye
        // field nahi hoga, tab badge bas nahi dikhega, crash nahi.
        day_counts?: { date: string; count: number }[];
      }
    >(
      `/bookings${s ? `?${s}` : ''}`,
    );
  },
  booking: (id: number) => apiRequest<BookingItem>(`/bookings/${id}`),
  approvals: (limit = 50, offset = 0) =>
    apiRequest<Page<ApprovalItem> & { decided?: DecidedApproval[] }>(
      `/approvals?limit=${limit}&offset=${offset}`,
    ),
  leads: (limit = 50, offset = 0) =>
    apiRequest<LeadsData>(`/leads?limit=${limit}&offset=${offset}`),
  // App bhasha backend me save (audit 29) — web wali hi setting.
  setUiLanguage: (uiLanguage: string) =>
    apiRequest<Record<string, unknown>>('/settings/ui-language', {
      method: 'POST',
      body: { ui_language: uiLanguage },
    }),
  notifications: (limit = 30, offset = 0) =>
    apiRequest<NotificationsData>(
      `/notifications?limit=${limit}&offset=${offset}`,
    ),
  notificationsBadge: () =>
    apiRequest<{ unread_count: number }>('/notifications/badge'),
  // Step 4 write action — web dashboard wale hi niyam backend par.
  bookingStatus: (id: number, status: 'completed' | 'cancelled' | 'no_show') =>
    apiRequest<{ booking: BookingItem; already: boolean }>(
      `/bookings/${id}/status`,
      { method: 'POST', body: { status } },
    ),
  bookingUndoComplete: (id: number) =>
    apiRequest<{ booking: BookingItem }>(`/bookings/${id}/undo-complete`, {
      method: 'POST',
      body: {},
    }),
  bookingReschedule: (id: number, newDate: string, newTime: string) =>
    apiRequest<{ booking: BookingItem; noop: boolean }>(
      `/bookings/${id}/reschedule`,
      { method: 'POST', body: { new_date: newDate, new_time: newTime } },
    ),
  approvalDecide: (
    id: number,
    decision: 'approved' | 'rejected',
    confirmHighDiscount = false,
  ) =>
    apiRequest<{
      decision: string;
      customer_message_sent: boolean;
      note: string | null;
      pending_count: number;
    }>(`/approvals/${id}/decide`, {
      method: 'POST',
      body: { decision, confirm_high_discount: confirmHighDiscount },
    }),
  notificationRead: (id: number) =>
    apiRequest<{ unread_count: number }>(`/notifications/${id}/read`, {
      method: 'POST',
      body: {},
    }),
  notificationsClearAll: () =>
    apiRequest<{ cleared: number; unread_count: number }>(
      '/notifications/clear-all',
      { method: 'POST', body: {} },
    ),
  // Ek-PDF onboarding (point 16): PDF bhejo, draft wapas; confirm
  // par wahi draft apply. Contract backend agent ke saath pakka hai.
  setupBusinessPdf: (file: { uri: string; name: string; mimeType?: string | null }) =>
    apiUpload<{ draft: SetupDraft }>('/setup/business-pdf', async () => {
      const form = new FormData();
      await appendFilePart(form, 'file', file, 'application/pdf');
      return form;
    }),
  setupBusinessPdfApply: (draft: SetupDraft) =>
    apiRequest<Record<string, unknown>>('/setup/business-pdf/apply', {
      method: 'POST',
      body: { draft },
    }),
  // Step 4 Connect WhatsApp — mobile router ka asal endpoint
  // (web settings wala hi niyam, sirf Number ID jata hai).
  whatsappConnect: (waPhoneNumberId: string) =>
    apiRequest<Record<string, unknown>>('/settings/whatsapp-connect', {
      method: 'POST',
      body: { wa_phone_number_id: waPhoneNumberId },
    }),
  whatsappDisconnect: () =>
    apiRequest<Record<string, unknown>>('/settings/whatsapp-disconnect', {
      method: 'POST',
      body: {},
    }),
  // Step 5 push token — session (device) se juda, business server se.
  pushTokenRegister: (expoPushToken: string, platform: string) =>
    apiRequest<{ push_registered: boolean }>('/push-token', {
      method: 'POST',
      body: { expo_push_token: expoPushToken, platform },
    }),
  pushTokenUnregister: () =>
    apiRequest<{ push_registered: boolean }>('/push-token', {
      method: 'DELETE',
    }),
  // Help Bot — saare endpoint wahi auth/refresh wale raste se.
  helpBotQa: (language: string) =>
    apiRequest<{ items: HelpBotQaItem[] }>(
      `/help-bot/qa?language=${encodeURIComponent(language)}`),
  helpBotState: (language: string, opts?: HelpBotCallOpts) =>
    apiRequest<{
      pending_draft: HelpBotDraft | null;
      last_change: {
        id: number | string; title?: string; can_undo?: boolean;
        changes?: HelpBotChange[];
      } | null;
    }>(`/help-bot/state?language=${encodeURIComponent(language)}`, {
      headers: hbHeaders(opts),
      signal: opts?.signal,
    }),
  helpBotMessage: (text: string, language: string, opts?: HelpBotCallOpts) =>
    apiRequest<HelpBotReply>('/help-bot/message', {
      method: 'POST',
      body: { text, language },
      headers: hbHeaders(opts),
      signal: opts?.signal,
    }),
  // Voice/photo multipart XHR wale upload raste se (Blob copy nahi,
  // asal bytes jate hain — logo wala sabak). File field ka naam
  // backend contract me pakka nahi tha, isliye wahi file 'audio'/
  // 'image' aur 'file' dono naam se jati hai; backend jo naam
  // padhta hai wahi uthayega, dusra ignore ho jayega.
  // Mic = dictation: server sirf suna hua text lautata hai
  // (mode=transcribe), draft/change kuch nahi banta. Text typing
  // bar me aata hai, send owner khud dabata hai.
  helpBotTranscribe: (
    file: { uri: string; name: string; mimeType?: string | null },
    language: string,
  ) =>
    apiUpload<{ text: string }>(
      '/help-bot/voice',
      async () => {
        const form = new FormData();
        // Sirf 'file' — pehle wahi recording 'audio' aur 'file'
        // dono me ja rahi thi, upload dugna slow tha.
        await appendFilePart(form, 'file', file, 'audio/m4a');
        form.append('language', language);
        form.append('mode', 'transcribe');
        return form;
      },
      35000,
    ),
  helpBotPhoto: (
    file: { uri: string; name: string; mimeType?: string | null },
    caption: string,
    language: string,
    opts?: HelpBotCallOpts,
  ) =>
    apiUpload<HelpBotReply>('/help-bot/photo', async () => {
      const form = new FormData();
      await appendFilePart(form, 'image', file, 'image/jpeg');
      await appendFilePart(form, 'file', file, 'image/jpeg');
      form.append('caption', caption);
      form.append('language', language);
      return form;
    }, 60000, opts),
  // PDF attachment: text server par nikalta hai, draft banta hai,
  // Haan dabane par hi apply hota hai.
  helpBotPdf: (
    file: { uri: string; name: string; mimeType?: string | null },
    caption: string,
    language: string,
    opts?: HelpBotCallOpts,
  ) =>
    apiUpload<HelpBotReply>('/help-bot/pdf', async () => {
      const form = new FormData();
      await appendFilePart(form, 'file', file, 'application/pdf');
      form.append('caption', caption);
      form.append('language', language);
      return form;
    }, 60000, opts),
  helpBotDraftConfirm: (
    draftId: number | string, language: string, opts?: HelpBotCallOpts,
  ) =>
    apiRequest<HelpBotReply>(
      `/help-bot/drafts/${encodeURIComponent(String(draftId))}/confirm`,
      {
        method: 'POST', body: { language },
        headers: hbHeaders(opts), signal: opts?.signal,
      },
    ),
  helpBotDraftReject: (
    draftId: number | string, language: string, opts?: HelpBotCallOpts,
  ) =>
    apiRequest<HelpBotReply>(
      `/help-bot/drafts/${encodeURIComponent(String(draftId))}/reject`,
      {
        method: 'POST', body: { language },
        headers: hbHeaders(opts), signal: opts?.signal,
      },
    ),
  helpBotChangeUndo: (
    changeId: number | string, language: string, opts?: HelpBotCallOpts,
  ) =>
    apiRequest<HelpBotReply>(
      `/help-bot/changes/${encodeURIComponent(String(changeId))}/undo`,
      {
        method: 'POST', body: { language },
        headers: hbHeaders(opts), signal: opts?.signal,
      },
    ),
};
