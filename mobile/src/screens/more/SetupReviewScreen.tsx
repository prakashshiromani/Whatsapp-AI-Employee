// Review setup — web onboarding.html ka 4-step wizard:
// 1 Type, 2 ek Business PDF (sab details ek saath), 3 draft check
// (sab sections editable, Confirm par apply), 4 WhatsApp connect
// (asal Number ID flow) + go-live checklist.
// Step 1 ka Continue aur aakhri Open dashboard asal API save par hi
// aage badhta hai; nakli tick/success kabhi nahi. Documents/Settings
// ke button tabhi dikhte hain jab coordinator handler de.
import { Ionicons } from '@expo/vector-icons';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as DocumentPicker from 'expo-document-picker';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Linking,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { api, apiRequest, type SetupDraft } from '../../api/client';
import { API_BASE_URL } from '../../config';
import { useSession } from '../../auth/session';
import { useActionError } from '../../components/ActionUi';
import { Badge, ErrorCard, FxSlide, LoadingCard, NoteLine, PageTitle, money } from '../../components/DataUi';
import { AudienceChips } from '../../components/AudienceChips';
import { ConfirmPopup } from '../../components/ConfirmPopup';
import {
  DateTimeField,
  formatTimeHHMM,
  parseISODate,
  parseTimeHHMM,
  toISODate,
} from '../../components/DateTimeField';
import { FxButton, type FxButtonState } from '../../components/FxButton';
import { FxPop } from '../../components/fx';
import { Gradient, GRADIENTS } from '../../components/Gradient';
import { useToast } from '../../components/Toast';
import { translateIn, type Lang } from '../../i18n';
import { playSound } from '../../sound';
import { colors, fonts, radius } from '../../theme';

// Web app/i18n.py ke onboarding shabd hu-bahu.
const STRINGS: Record<string, Record<Lang, string>> = {
 "onboarding.title": {
  "hinglish": "First-time setup",
  "english": "First-time setup",
  "hindi": "First-time setup"
 },
 "onboarding.sub": {
  "hinglish": "4 steps · About 10 minutes",
  "english": "4 steps · About 10 minutes",
  "hindi": "4 steps · About 10 minutes"
 },
 "onboarding.dot_type": {
  "hinglish": "Type",
  "english": "Type",
  "hindi": "Type"
 },
 "onboarding.dot_price": {
  "hinglish": "Business PDF",
  "english": "Business PDF",
  "hindi": "Business PDF"
 },
 "onboarding.dot_draft": {
  "hinglish": "Check",
  "english": "Check",
  "hindi": "Check"
 },
 "onboarding.dot_whatsapp": {
  "hinglish": "WhatsApp",
  "english": "WhatsApp",
  "hindi": "WhatsApp"
 },
 "onboarding.step1_title": {
  "hinglish": "Step 1 · Choose your business type",
  "english": "Step 1 · Choose your business type",
  "hindi": "Step 1 · Choose your business type"
 },
 "onboarding.pick_type_hint": {
  "hinglish": "Choose one type",
  "english": "Choose one type",
  "hindi": "Choose one type"
 },
 "onboarding.next": {
  "hinglish": "Continue",
  "english": "Continue",
  "hindi": "Continue"
 },
 "onboarding.step2_title": {
  "hinglish": "Step 2 · Add one business PDF",
  "english": "Step 2 · Add one business PDF",
  "hindi": "Step 2 · Add one business PDF"
 },
 "onboarding.step2_card_title": {
  "hinglish": "One PDF with all business details",
  "english": "One PDF with all business details",
  "hindi": "One PDF with all business details"
 },
 "onboarding.step2_card_sub": {
  "hinglish": "Services/prices, staff, timings, holidays, FAQs — all in one PDF",
  "english": "Services/prices, staff, timings, holidays, FAQs — all in one PDF",
  "hindi": "Services/prices, staff, timings, holidays, FAQs — all in one PDF"
 },
 "onboarding.step2_choose_file": {
  "hinglish": "Choose file",
  "english": "Choose file",
  "hindi": "Choose file"
 },
 "onboarding.step2_return_line": {
  "hinglish": "After adding the file, come back here — the price draft is checked in Step 3.",
  "english": "After adding the file, come back here — the price draft is checked in Step 3.",
  "hindi": "After adding the file, come back here — the price draft is checked in Step 3."
 },
 "onboarding.step2_return_link": {
  "hinglish": "Back to onboarding",
  "english": "Back to onboarding",
  "hindi": "Back to onboarding"
 },
 "onboarding.step2_note": {
  "hinglish": "Without a price list, the bot won't quote prices.",
  "english": "Without a price list, the bot won't quote prices.",
  "hindi": "Without a price list, the bot won't quote prices."
 },
 "onboarding.back": {
  "hinglish": "Back",
  "english": "Back",
  "hindi": "Back"
 },
 "onboarding.step3_title": {
  "hinglish": "Step 3 · Check everything and Confirm",
  "english": "Step 3 · Check everything and Confirm",
  "hindi": "Step 3 · Check everything and Confirm"
 },
 "onboarding.step3_text": {
  "hinglish": "Check every price. New prices apply only after Confirm.",
  "english": "Check every price. New prices apply only after Confirm.",
  "hindi": "Check every price. New prices apply only after Confirm."
 },
 "onboarding.step3_note": {
  "hinglish": "After Confirm, you can still restore old prices from Documents.",
  "english": "After Confirm, you can still restore old prices from Documents.",
  "hindi": "After Confirm, you can still restore old prices from Documents."
 },
 "onboarding.step3_no_price_line": {
  "hinglish": "No price draft yet. Without a price list, the bot won't quote prices.",
  "english": "No price draft yet. Without a price list, the bot won't quote prices.",
  "hindi": "No price draft yet. Without a price list, the bot won't quote prices."
 },
 "onboarding.step3_upload_link": {
  "hinglish": "Add the price list in Documents",
  "english": "Add the price list in Documents",
  "hindi": "Add the price list in Documents"
 },
 "onboarding.step3_skip": {
  "hinglish": "I will add it later",
  "english": "I will add it later",
  "hindi": "I will add it later"
 },
 "onboarding.step4_title": {
  "hinglish": "Step 4 · Connect WhatsApp",
  "english": "Step 4 · Connect WhatsApp",
  "hindi": "Step 4 · Connect WhatsApp"
 },
 "onboarding.step4_done": {
  "hinglish": "Setup done — your AI employee is ready. A test message has been sent.",
  "english": "Setup done — your AI employee is ready. A test message has been sent.",
  "hindi": "Setup done — your AI employee is ready. A test message has been sent."
 },
 "onboarding.step4_number_label": {
  "hinglish": "WhatsApp number",
  "english": "WhatsApp number",
  "hindi": "WhatsApp number"
 },
 "onboarding.step4_number_missing": {
  "hinglish": "Number not connected yet",
  "english": "Number not connected yet",
  "hindi": "Number not connected yet"
 },
 "onboarding.step4_pending_badge": {
  "hinglish": "Pending",
  "english": "Pending",
  "hindi": "Pending"
 },
 "onboarding.step4_pending_text": {
  "hinglish": "Send the 6-digit code from your business WhatsApp. Setup completes when it arrives.",
  "english": "Send the 6-digit code from your business WhatsApp. Setup completes when it arrives.",
  "hindi": "Send the 6-digit code from your business WhatsApp. Setup completes when it arrives."
 },
 "onboarding.step4_connect": {
  "hinglish": "Connect WhatsApp",
  "english": "Connect WhatsApp",
  "hindi": "Connect WhatsApp"
 },
 "onboarding.step4_open_dashboard": {
  "hinglish": "Open dashboard — Today",
  "english": "Open dashboard — Today",
  "hindi": "Open dashboard — Today"
 },
 "onboarding.checklist_title": {
  "hinglish": "Setup checklist",
  "english": "Setup checklist",
  "hindi": "Setup checklist"
 },
 "onboarding.checklist_done": {
  "hinglish": "Done",
  "english": "Done",
  "hindi": "Done"
 },
 "onboarding.checklist_note": {
  "hinglish": "Note",
  "english": "Note",
  "hindi": "Note"
 },
 "onboarding.checklist_pending": {
  "hinglish": "Pending",
  "english": "Pending",
  "hindi": "Pending"
 },
 "settings.audience": {
  "hinglish": "Who is this shop for",
  "english": "Who is this shop for",
  "hindi": "Who is this shop for"
 },
 "settings.audience_sub": {
  "hinglish": "This helps the bot answer correctly. If not chosen, questions go to your team.",
  "english": "This helps the bot answer correctly. If not chosen, questions go to your team.",
  "hindi": "This helps the bot answer correctly. If not chosen, questions go to your team."
 },
 "settings.audience_mens": {
  "hinglish": "Men only",
  "english": "Men only",
  "hindi": "Men only"
 },
 "settings.audience_womens": {
  "hinglish": "Women only",
  "english": "Women only",
  "hindi": "Women only"
 },
 "settings.audience_both": {
  "hinglish": "Both",
  "english": "Both",
  "hindi": "Both"
 },
 "settings.audience_unset": {
  "hinglish": "Not set yet",
  "english": "Not set yet",
  "hindi": "Not set yet"
 }
};

const EXTRA: Record<string, Record<Lang, string>> = {
  saved: { hinglish: 'Saved', english: 'Saved', hindi: 'Saved' },
  back: { hinglish: 'Back', english: 'Back', hindi: 'Back' },
  staff_note: {
    hinglish: 'Tum staff login se aaye ho — setup dekh sakte ho, badlav sirf owner kar sakta hai.',
    english: 'You are signed in with a staff login — you can view setup, only the owner can change it.',
    hindi: 'आप स्टाफ़ लॉगिन से आए हैं — सेटअप देख सकते हैं, बदलाव सिर्फ़ मालिक कर सकता है।',
  },
  pdf_what_pre: { hinglish: 'In one PDF: ', english: 'In one PDF: ', hindi: 'In one PDF: ' },
  pdf_what_bold: { hinglish: 'services and prices, staff and their timings, opening hours, holidays and FAQs', english: 'services and prices, staff and their timings, opening hours, holidays and FAQs', hindi: 'services and prices, staff and their timings, opening hours, holidays and FAQs' },
  pdf_what_post: { hinglish: ' — the app sets everything up itself.', english: ' — the app sets everything up itself.', hindi: ' — the app sets everything up itself.' },
  template_download: { hinglish: 'Download template PDF', english: 'Download template PDF', hindi: 'Download template PDF' },
  pdf_choose_again: { hinglish: 'Choose another PDF', english: 'Choose another PDF', hindi: 'Choose another PDF' },
  pdf_chosen: { hinglish: 'Chosen file', english: 'Chosen file', hindi: 'Chosen file' },
  pdf_not_pdf: { hinglish: 'This is not a PDF — choose a PDF file', english: 'This is not a PDF — choose a PDF file', hindi: 'This is not a PDF — choose a PDF file' },
  pdf_too_big: { hinglish: 'File is over 10 MB — add a smaller PDF', english: 'File is over 10 MB — add a smaller PDF', hindi: 'File is over 10 MB — add a smaller PDF' },
  pdf_read_done: { hinglish: 'PDF read — now check everything', english: 'PDF read — now check everything', hindi: 'PDF read — now check everything' },
  pdf_note_pre: { hinglish: 'Adding the PDF changes nothing live — ', english: 'Adding the PDF changes nothing live — ', hindi: 'Adding the PDF changes nothing live — ' },
  pdf_note_bold: { hinglish: 'only when you Confirm in Step 3', english: 'only when you Confirm in Step 3', hindi: 'only when you Confirm in Step 3' },
  pdf_note_post: { hinglish: ' does the full setup apply.', english: ' does the full setup apply.', hindi: ' does the full setup apply.' },
  draft_none: { hinglish: 'No draft yet — add the PDF in Step 2 first.', english: 'No draft yet — add the PDF in Step 2 first.', hindi: 'No draft yet — add the PDF in Step 2 first.' },
  draft_check_pre: { hinglish: 'Everything read from the PDF is below — ', english: 'Everything read from the PDF is below — ', hindi: 'Everything read from the PDF is below — ' },
  draft_check_bold: { hinglish: 'check and fix anything', english: 'check and fix anything', hindi: 'check and fix anything' },
  draft_check_post: { hinglish: '. Confirm applies the setup.', english: '. Confirm applies the setup.', hindi: '. Confirm applies the setup.' },
  draft_warnings: { hinglish: 'Please note', english: 'Please note', hindi: 'Please note' },
  draft_bad_service: { hinglish: 'Every service needs a name and a valid price', english: 'Every service needs a name and a valid price', hindi: 'Every service needs a name and a valid price' },
  draft_apply: { hinglish: 'Confirm — apply full setup', english: 'Confirm — apply full setup', hindi: 'Confirm — apply full setup' },
  draft_applied: { hinglish: 'Setup applied — services, staff, hours and FAQs are set', english: 'Setup applied — services, staff, hours and FAQs are set', hindi: 'Setup applied — services, staff, hours and FAQs are set' },
  draft_apply_note_pre: { hinglish: 'On Confirm, ', english: 'On Confirm, ', hindi: 'On Confirm, ' },
  draft_apply_note_bold: { hinglish: 'services, staff, hours, holidays and FAQs together', english: 'services, staff, hours, holidays and FAQs together', hindi: 'services, staff, hours, holidays and FAQs together' },
  draft_apply_note_post: { hinglish: ' are applied — you can change anything later in Settings.', english: ' are applied — you can change anything later in Settings.', hindi: ' are applied — you can change anything later in Settings.' },
  sec_business: { hinglish: 'Business', english: 'Business', hindi: 'Business' },
  sec_services: { hinglish: 'Services and prices', english: 'Services and prices', hindi: 'Services and prices' },
  sec_staff: { hinglish: 'Staff and timings', english: 'Staff and timings', hindi: 'Staff and timings' },
  sec_hours: { hinglish: 'Opening hours', english: 'Opening hours', hindi: 'Opening hours' },
  sec_holidays: { hinglish: 'Closed days (holidays)', english: 'Closed days (holidays)', hindi: 'Closed days (holidays)' },
  sec_faqs: { hinglish: 'Questions and answers (FAQ)', english: 'Questions and answers (FAQ)', hindi: 'Questions and answers (FAQ)' },
  f_name: { hinglish: 'Name', english: 'Name', hindi: 'Name' },
  f_type: { hinglish: 'Type', english: 'Type', hindi: 'Type' },
  f_phone: { hinglish: 'Phone', english: 'Phone', hindi: 'Phone' },
  f_address: { hinglish: 'Address', english: 'Address', hindi: 'Address' },
  f_service: { hinglish: 'Service', english: 'Service', hindi: 'Service' },
  f_price: { hinglish: 'Price (₹)', english: 'Price (₹)', hindi: 'Price (₹)' },
  f_duration: { hinglish: 'Duration (minutes)', english: 'Duration (minutes)', hindi: 'Duration (minutes)' },
  f_staff_services: { hinglish: 'Which services (comma separated)', english: 'Which services (comma separated)', hindi: 'Which services (comma separated)' },
  f_start: { hinglish: 'Start', english: 'Start', hindi: 'Start' },
  f_end: { hinglish: 'End', english: 'End', hindi: 'End' },
  f_break_start: { hinglish: 'Break start', english: 'Break start', hindi: 'Break start' },
  f_break_end: { hinglish: 'Break end', english: 'Break end', hindi: 'Break end' },
  f_weekly_off: { hinglish: 'Weekly off (like Sunday)', english: 'Weekly off (like Sunday)', hindi: 'Weekly off (like Sunday)' },
  f_open: { hinglish: 'Open', english: 'Open', hindi: 'Open' },
  f_close: { hinglish: 'Close', english: 'Close', hindi: 'Close' },
  f_closed: { hinglish: 'Closed', english: 'Closed', hindi: 'Closed' },
  f_date: { hinglish: 'Date', english: 'Date', hindi: 'Date' },
  f_label: { hinglish: 'Reason (like Christmas)', english: 'Reason (like Christmas)', hindi: 'Reason (like Christmas)' },
  f_question: { hinglish: 'Question', english: 'Question', hindi: 'Question' },
  f_answer: { hinglish: 'Answer', english: 'Answer', hindi: 'Answer' },
  f_delete: { hinglish: 'Remove', english: 'Remove', hindi: 'Remove' },
  add_service: { hinglish: 'Add service', english: 'Add service', hindi: 'Add service' },
  add_staff: { hinglish: 'Add staff', english: 'Add staff', hindi: 'Add staff' },
  add_holiday: { hinglish: 'Add closed day', english: 'Add closed day', hindi: 'Add closed day' },
  add_faq: { hinglish: 'Add FAQ', english: 'Add FAQ', hindi: 'Add FAQ' },
  wa_number_id: { hinglish: 'WhatsApp Number ID', english: 'WhatsApp Number ID', hindi: 'WhatsApp Number ID' },
  wa_guide_pre: { hinglish: 'In the Meta dashboard go to ', english: 'In the Meta dashboard go to ', hindi: 'In the Meta dashboard go to ' },
  wa_guide_bold: { hinglish: 'Use cases → Connect on WhatsApp → Customize → Basic setup', english: 'Use cases → Connect on WhatsApp → Customize → Basic setup', hindi: 'Use cases → Connect on WhatsApp → Customize → Basic setup' },
  wa_guide_post: { hinglish: ' — paste the Phone Number ID here (digits only). Then send the 6-digit code from your business WhatsApp.', english: ' — paste the Phone Number ID here (digits only). Then send the 6-digit code from your business WhatsApp.', hindi: ' — paste the Phone Number ID here (digits only). Then send the 6-digit code from your business WhatsApp.' },
  wa_id_bad: { hinglish: 'Enter a valid Number ID (digits only, 8–20 digits)', english: 'Enter a valid Number ID (digits only, 8–20 digits)', hindi: 'Enter a valid Number ID (digits only, 8–20 digits)' },
  wa_saved: { hinglish: 'Number ID saved', english: 'Number ID saved', hindi: 'Number ID saved' },
  wa_saved_title: { hinglish: 'Number connected', english: 'Number connected', hindi: 'Number connected' },
  wa_change: { hinglish: 'Change number', english: 'Change number', hindi: 'Change number' },
  wa_remove: { hinglish: 'Remove', english: 'Remove', hindi: 'Remove' },
  wa_keep: { hinglish: 'Keep current number', english: 'Keep current number', hindi: 'Keep current number' },
  wa_removed: { hinglish: 'WhatsApp number removed', english: 'WhatsApp number removed', hindi: 'WhatsApp number removed' },
  wa_remove_msg: { hinglish: 'Remove the WhatsApp number? The bot will not reply to customers until a new number is connected.', english: 'Remove the WhatsApp number? The bot will not reply to customers until a new number is connected.', hindi: 'Remove the WhatsApp number? The bot will not reply to customers until a new number is connected.' },
  draft_row: { hinglish: 'Draft price', english: 'Draft price', hindi: 'Draft price' },
  step_of: { hinglish: 'Step {n} of 4', english: 'Step {n} of 4', hindi: 'Step {n} of 4' },
};

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (o: Obj, ...keys: string[]): string => {
  for (const k of keys) if (typeof o[k] === 'string' && o[k]) return o[k] as string;
  for (const k of keys) if (typeof o[k] === 'number') return String(o[k]);
  return '';
};
const num = (o: Obj, ...keys: string[]): number | null => {
  for (const k of keys) {
    if (typeof o[k] === 'number' && Number.isFinite(o[k])) return o[k] as number;
    if (typeof o[k] === 'string' && o[k] !== '' && Number.isFinite(Number(o[k]))) return Number(o[k]);
  }
  return null;
};
const bool = (o: Obj, ...keys: string[]): boolean | null => {
  for (const k of keys) {
    if (typeof o[k] === 'boolean') return o[k] as boolean;
    if (o[k] === 1 || o[k] === '1') return true;
    if (o[k] === 0 || o[k] === '0') return false;
  }
  return null;
};

const TYPE_META: Record<string, { label: string; meta: string; icon: keyof typeof Ionicons.glyphMap }> = {
  salon: { label: 'Salon', meta: 'Service · Slot · Booking', icon: 'cut-outline' },
  kirana: { label: 'Kirana', meta: 'Item · Delivery time · Order', icon: 'basket-outline' },
  clinic: { label: 'Clinic', meta: 'Service · Slot · Appointment', icon: 'medkit-outline' },
  coaching: { label: 'Coaching', meta: 'Course · Batch', icon: 'school-outline' },
};

const DAYS: { key: string; label: string }[] = [
  { key: 'mon', label: 'Monday' },
  { key: 'tue', label: 'Tuesday' },
  { key: 'wed', label: 'Wednesday' },
  { key: 'thu', label: 'Thursday' },
  { key: 'fri', label: 'Friday' },
  { key: 'sat', label: 'Saturday' },
  { key: 'sun', label: 'Sunday' },
];

let draftUidSeq = 0;
const nextDraftUid = () => `row-${++draftUidSeq}`;

function normalizeDraft(raw: unknown): SetupDraft {
  const d = obj(raw);
  const b = obj(d.business);
  const hoursRaw = obj(d.hours);
  const hours: SetupDraft['hours'] = {};
  for (const { key } of DAYS) {
    const v = hoursRaw[key];
    hours[key] =
      Array.isArray(v) && v.length >= 2
        ? [String(v[0] ?? ''), String(v[1] ?? '')]
        : null;
  }
  return {
    business: {
      name: str(b, 'name'),
      type: str(b, 'type'),
      audience: str(b, 'audience'),
      phone: str(b, 'phone'),
      address: str(b, 'address'),
    },
    services: arr(d.services).map((r) => {
      const o = obj(r);
      return {
        _uid: nextDraftUid(),
        name: str(o, 'name'),
        // Price na aaye to 0/Free jhooth nahi — NaN rahega,
        // field khaali dikhega aur Confirm pehle sahi price mangega.
        price: num(o, 'price', 'price_inr') ?? NaN,
        duration_min: num(o, 'duration_min') ?? 0,
      };
    }),
    staff: arr(d.staff).map((r) => {
      const o = obj(r);
      return {
        _uid: nextDraftUid(),
        name: str(o, 'name'),
        services: arr(o.services).map((x) =>
          typeof x === 'string' ? x : str(obj(x), 'name'),
        ).filter(Boolean),
        start: str(o, 'start'),
        end: str(o, 'end'),
        break_start: str(o, 'break_start') || null,
        break_end: str(o, 'break_end') || null,
        weekly_off:
          typeof o.weekly_off === 'string' || Array.isArray(o.weekly_off)
            ? (o.weekly_off as string | string[])
            : null,
      };
    }),
    hours,
    closed_dates: arr(d.closed_dates).map((r) => {
      const o = obj(r);
      return { _uid: nextDraftUid(), date: str(o, 'date'), label: str(o, 'label') };
    }),
    faqs: arr(d.faqs).map((r) => {
      const o = obj(r);
      return { _uid: nextDraftUid(), q: str(o, 'q', 'question'), a: str(o, 'a', 'answer') };
    }),
    warnings: arr(d.warnings).map((w) =>
      typeof w === 'string' ? w : str(obj(w), 'message', 'text'),
    ).filter(Boolean),
    removed_services: arr(d.removed_services) as SetupDraft['removed_services'],
    profile_changes: (Array.isArray(d.profile_changes) || (d.profile_changes && typeof d.profile_changes === 'object')
      ? d.profile_changes
      : undefined) as SetupDraft['profile_changes'],
    audience_change: (d.audience_change ?? undefined) as SetupDraft['audience_change'],
    can_confirm: typeof d.can_confirm === 'boolean' ? d.can_confirm : undefined,
  };
}

export function SetupReviewScreen({
  onBack,
  onFinish,
}: {
  onBack?: () => void;
  onOpenDocuments?: () => void;
  onOpenSettings?: () => void;
  onFinish?: () => void;
} = {}) {
  const { showToast } = useToast();
  const actionError = useActionError('english');
  const qc = useQueryClient();
  const { state } = useSession();
  const user = state.status === 'signedIn' ? state.user : null;
  const isOwner = state.status === 'signedIn' && state.role === 'owner';

  // Onboarding ke chaaron step sirf basic English me (Shivam, 2027-01-02) —
  // app ki bhasha jo bhi ho, yahan Hinglish/Hindi nahi aayegi.
  const s = useCallback((key: string, vars?: Record<string, string>) => {
    let text = STRINGS[key]?.english ?? EXTRA[key]?.english;
    if (!text) return translateIn('english', key, vars);
    if (vars) for (const [k, v] of Object.entries(vars)) text = text.replaceAll(`{${k}}`, v);
    return text;
  }, []);

  const q = useQuery({
    queryKey: ['setup-review'],
    queryFn: () => apiRequest<Obj>('/setup-review'),
  });
  const data = obj(q.data);
  const profile = obj(data.profile ?? data.business);
  const whatsapp = obj(data.whatsapp ?? data.wa);
  const typesFromApi = arr(data.types).map((r) => {
    const o = obj(r);
    const key = str(o, 'key', 'value', 'type');
    return {
      key,
      label: str(o, 'label', 'name') || TYPE_META[key]?.label || key,
      meta: str(o, 'detail', 'meta') || TYPE_META[key]?.meta || '',
      icon: TYPE_META[key]?.icon ?? ('briefcase-outline' as const),
    };
  }).filter((x) => x.key);
  const types = typesFromApi.length
    ? typesFromApi
    : Object.entries(TYPE_META).map(([key, v]) => ({ key, label: v.label, meta: v.meta, icon: v.icon }));
  const checklist = arr(data.go_live_checklist ?? data.checklist).map((r) => {
    const o = obj(r);
    return {
      label: str(o, 'label', 'title'),
      note: str(o, 'note', 'sub', 'detail'),
      done: (o.done === null ? null : bool(o, 'done', 'is_done')) as boolean | null,
      link: str(o, 'link'),
      linkLabel: str(o, 'link_label'),
    };
  }).filter((x) => x.label);
  const waConnected =
    bool(whatsapp, 'connected', 'is_connected') ??
    bool(data, 'wa_connected', 'whatsapp_connected') ??
    str(whatsapp, 'state', 'status').toLowerCase() === 'connected';
  const waPending =
    bool(data, 'wa_setup_pending') ??
    bool(whatsapp, 'setup_pending', 'pending') ??
    false;
  const waMasked =
    str(whatsapp, 'number_masked', 'masked_number', 'phone_number_id_masked', 'number') ||
    str(data, 'wa_number_masked');

  const [step, setStep] = useState(1);
  const [bizType, setBizType] = useState('');
  const [audience, setAudience] = useState('');
  const [btnState, setBtnState] = useState<Record<string, FxButtonState>>({});
  const [error, setError] = useState('');
  const lock = useRef(new Set<string>());
  const inited = useRef(false);
  // Ek-PDF draft (Step 2 upload -> Step 3 check/edit -> apply).
  const [draft, setDraft] = useState<SetupDraft | null>(null);
  const [draftFile, setDraftFile] = useState('');
  const [applied, setApplied] = useState(false);
  // Step 4 WhatsApp connect.
  const [waId, setWaId] = useState('');
  const [waChange, setWaChange] = useState(false);
  const [waLocal, setWaLocal] = useState<'saved' | 'removed' | null>(null);
  // Audit-3: proof code owner ko dikhana lazmi hai.
  const [waClaimCode, setWaClaimCode] = useState('');
  const [waClaimMsg, setWaClaimMsg] = useState('');
  const [confirmRemoveWa, setConfirmRemoveWa] = useState(false);

  const businessId = state.status === 'signedIn' ? state.business?.id : undefined;
  const draftKey = businessId ? `m7.setup-draft:${businessId}` : null;
  const draftRestored = useRef(false);
  useEffect(() => {
    if (!draftKey || draftRestored.current) return;
    draftRestored.current = true;
    AsyncStorage.getItem(draftKey)
      .then((raw) => {
        if (!raw) return;
        try {
          const saved = JSON.parse(raw) as { draft?: unknown; file?: string };
          if (saved.draft) {
            setDraft(normalizeDraft(saved.draft));
            setDraftFile(saved.file ?? '');
          }
        } catch {
          // Kharab saved draft chup-chaap chhodo, crash nahi.
        }
      })
      .catch(() => undefined);
  }, [draftKey]);
  useEffect(() => {
    if (!draftKey || !draftRestored.current) return;
    if (draft && !applied) {
      void AsyncStorage.setItem(
        draftKey,
        JSON.stringify({ draft, file: draftFile }),
      ).catch(() => undefined);
    }
  }, [draft, draftFile, draftKey, applied]);

  const waSaved =
    waLocal === 'saved'
      ? true
      : waLocal === 'removed'
        ? false
        : waConnected || waPending || !!waMasked;

  useEffect(() => {
    if (!q.data || inited.current) return;
    inited.current = true;
    setBizType(str(data, 'biz_type', 'type') || str(profile, 'biz_type', 'type', 'business_type'));
    setAudience(str(data, 'audience') || str(profile, 'audience'));
    const initial = num(data, 'wizard_step', 'step', 'current_step');
    // Purana wizard Step 3 (price draft) ab ek-PDF check hai —
    // draft session me hi banta hai, isliye wahan se Step 2 par lao.
    if (initial && initial >= 1 && initial <= 4) setStep(initial === 3 ? 2 : initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q.data]);

  const save = useCallback(
    async (key: string, body: Obj, after: () => void) => {
      if (lock.current.has(key)) return;
      lock.current.add(key);
      setError('');
      setBtnState((b) => ({ ...b, [key]: 'busy' }));
      try {
        await apiRequest(body.step === 4 ? '/setup-review/finish' : '/setup-review/type', { method: 'POST', body: body.step === 4 ? {} : { biz_type: body.biz_type, audience: body.audience } });
        setBtnState((b) => ({ ...b, [key]: 'success' }));
        showToast(s('saved'), 'success');
        void qc.invalidateQueries({ queryKey: ['setup-review'] });
        void qc.invalidateQueries({ queryKey: ['settings'] });
        setTimeout(() => {
          setBtnState((b) => ({ ...b, [key]: 'idle' }));
          after();
        }, 650);
      } catch (e) {
        setBtnState((b) => ({ ...b, [key]: 'idle' }));
        setError(actionError(e));
        void playSound('error');
      } finally {
        lock.current.delete(key);
      }
    },
    [actionError, qc, s, showToast],
  );

  async function pickAndUploadPdf() {
    if (!isOwner || lock.current.has('pdf')) return;
    lock.current.add('pdf');
    setError('');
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
        setError(s('pdf_not_pdf'));
        return;
      }
      if (asset.size && asset.size > 10 * 1024 * 1024) {
        setError(s('pdf_too_big'));
        return;
      }
      setBtnState((b) => ({ ...b, pdf: 'busy' }));
      const res = await api.setupBusinessPdf({
        uri: asset.uri,
        name: asset.name,
        mimeType: asset.mimeType,
      });
      setDraft(normalizeDraft(res.draft));
      setDraftFile(asset.name);
      setApplied(false);
      setBtnState((b) => ({ ...b, pdf: 'success' }));
      showToast(s('pdf_read_done'), 'success');
      setTimeout(() => {
        setBtnState((b) => ({ ...b, pdf: 'idle' }));
        setStep(3);
      }, 650);
    } catch (e) {
      setBtnState((b) => ({ ...b, pdf: 'idle' }));
      setError(actionError(e));
      void playSound('error');
    } finally {
      lock.current.delete('pdf');
    }
  }

  async function applyDraft() {
    if (!draft || !isOwner || lock.current.has('apply')) return;
    if (draft.can_confirm === false) {
      setError(translateIn('english', 'doc.blocked'));
      return;
    }
    const badService = draft.services.some(
      (sv) => !sv.name.trim() || !Number.isFinite(sv.price) || sv.price < 0,
    );
    if (badService) {
      setError(s('draft_bad_service'));
      return;
    }
    lock.current.add('apply');
    setError('');
    setBtnState((b) => ({ ...b, apply: 'busy' }));
    try {
      await api.setupBusinessPdfApply({
        ...draft,
        services: draft.services.map(({ _uid, ...rest }) => rest),
        staff: draft.staff.map(({ _uid, ...rest }) => rest),
        closed_dates: draft.closed_dates.map(({ _uid, ...rest }) => rest),
        faqs: draft.faqs.map(({ _uid, ...rest }) => rest),
      });
      setBtnState((b) => ({ ...b, apply: 'success' }));
      setApplied(true);
      if (draftKey) void AsyncStorage.removeItem(draftKey).catch(() => undefined);
      showToast(s('draft_applied'), 'success');
      void qc.invalidateQueries({ queryKey: ['setup-review'] });
      void qc.invalidateQueries({ queryKey: ['settings'] });
      void qc.invalidateQueries({ queryKey: ['services'] });
      void qc.invalidateQueries({ queryKey: ['documents'] });
      void qc.invalidateQueries({ queryKey: ['home'] });
      setTimeout(() => {
        setBtnState((b) => ({ ...b, apply: 'idle' }));
        setStep(4);
      }, 800);
    } catch (e) {
      setBtnState((b) => ({ ...b, apply: 'idle' }));
      setError(actionError(e));
      void playSound('error');
    } finally {
      lock.current.delete('apply');
    }
  }

  async function connectWhatsApp() {
    const id = waId.trim();
    if (!/^\d{8,20}$/.test(id)) {
      setError(s('wa_id_bad'));
      return;
    }
    if (lock.current.has('wa')) return;
    lock.current.add('wa');
    setError('');
    setBtnState((b) => ({ ...b, wa: 'busy' }));
    try {
      const res = await api.whatsappConnect(id);
      const claimCode = typeof res?.wa_claim_code === 'string' ? res.wa_claim_code : '';
      const sendTo = typeof res?.wa_claim_send_to === 'string' ? res.wa_claim_send_to : '';
      setWaClaimCode(claimCode);
      // Server message Hinglish hai; onboarding me basic English hi dikhega.
      setWaClaimMsg(
        claimCode
          ? `Send this code from your business WhatsApp${sendTo ? ` to ${sendTo}` : ''}. The code works for 30 minutes.`
          : 'Meta could not verify this Number ID. Check it and connect again.',
      );
      setBtnState((b) => ({ ...b, wa: 'success' }));
      setWaLocal('saved');
      setWaChange(false);
      setWaId('');
      showToast(s('wa_saved'), 'success');
      void qc.invalidateQueries({ queryKey: ['setup-review'] });
      void qc.invalidateQueries({ queryKey: ['settings'] });
      setTimeout(() => setBtnState((b) => ({ ...b, wa: 'idle' })), 900);
    } catch (e) {
      setBtnState((b) => ({ ...b, wa: 'idle' }));
      setError(actionError(e));
      void playSound('error');
    } finally {
      lock.current.delete('wa');
    }
  }

  async function removeWhatsApp() {
    setConfirmRemoveWa(false);
    if (lock.current.has('waRemove')) return;
    lock.current.add('waRemove');
    setBtnState((b) => ({ ...b, waRemove: 'busy' }));
    try {
      await api.whatsappDisconnect();
      setWaLocal('removed');
      setWaChange(false);
      showToast(s('wa_removed'));
      void qc.invalidateQueries({ queryKey: ['setup-review'] });
      void qc.invalidateQueries({ queryKey: ['settings'] });
    } catch (e) {
      setError(actionError(e));
      void playSound('error');
    } finally {
      setBtnState((b) => ({ ...b, waRemove: 'idle' }));
      lock.current.delete('waRemove');
    }
  }

  const patchDraft = (fn: (d: SetupDraft) => SetupDraft) =>
    setDraft((d) => (d ? fn(d) : d));

  const dots = [
    s('onboarding.dot_type'),
    s('onboarding.dot_price'),
    s('onboarding.dot_draft'),
    s('onboarding.dot_whatsapp'),
  ];

  const primaryBtn = (key: string, label: string, onPress: () => void, disabled = false) => (
    <FxButton
      variant={key === 'finish' ? 'confirm' : 'morph'}
      state={btnState[key] ?? 'idle'}
      disabled={disabled}
      onPress={onPress}
      accessibilityLabel={label}
      outerStyle={styles.primaryOuter}
      style={styles.primaryBtn}
      background={<Gradient colors={disabled ? ['#B9CBDC', '#9FB6CC'] : GRADIENTS.primary} style={styles.btnBg} />} // disabled: grey gradient, opacity nahi
      busyContent={<Text style={styles.primaryText}>{translateIn('english', 'common.loading')}</Text>}
      successContent={<Text style={styles.successText}>✓ {s('saved')}</Text>}
    >
      <Text style={styles.primaryText}>{label}</Text>
    </FxButton>
  );
  const ghostBtn = (label: string, onPress: () => void) => (
    <FxButton
      variant="tap"
      onPress={onPress}
      accessibilityLabel={label}
      outerStyle={styles.primaryOuter}
      style={styles.ghostBtn}
    >
      <Text style={styles.ghostText}>{label}</Text>
    </FxButton>
  );
  const foot = (backTo: number | null, next: React.ReactNode) => (
    <View style={styles.foot}>
      {backTo ? (
        <Pressable
          onPress={() => setStep(backTo)}
          accessibilityRole="button"
          accessibilityLabel={s('onboarding.back')}
          hitSlop={6}
          style={styles.backLink}
        >
          <Text style={styles.backLinkText}>← {s('onboarding.back')}</Text>
        </Pressable>
      ) : (
        <View style={styles.backLink} />
      )}
      {next}
    </View>
  );
  const note = (text: React.ReactNode) => (
    <View style={styles.obNote}>
      <Ionicons name="information-circle-outline" size={18} color={colors.accentDeep} />
      <Text style={styles.obNoteText}>{text}</Text>
    </View>
  );
  const field = (
    label: string,
    value: string,
    onChangeText: (v: string) => void,
    opts?: { numeric?: boolean; multiline?: boolean; flex?: boolean },
  ) => (
    <View style={[styles.editField, opts?.flex && styles.editFieldFlex]}>
      <Text style={styles.editLabel}>{label}</Text>
      <TextInput
        value={value}
        onChangeText={onChangeText}
        editable={isOwner}
        keyboardType={opts?.numeric ? 'numeric' : 'default'}
        multiline={opts?.multiline}
        accessibilityLabel={label}
        style={[styles.editInput, opts?.multiline && styles.editInputMulti]}
      />
    </View>
  );
  const deleteBtn = (label: string, onPress: () => void) =>
    isOwner ? (
      <Pressable
        onPress={onPress}
        accessibilityRole="button"
        accessibilityLabel={label}
        hitSlop={10}
        style={styles.deleteBtn}
      >
        <Ionicons name="trash-outline" size={19} color="#DC2626" />
      </Pressable>
    ) : null;
  const addBtn = (label: string, onPress: () => void) =>
    isOwner ? (
      <Pressable
        onPress={onPress}
        accessibilityRole="button"
        accessibilityLabel={label}
        hitSlop={6}
        style={({ pressed }) => [styles.addRowBtn, pressed && styles.chipPressed]}
      >
        <Ionicons name="add" size={17} color={colors.brandDeep} />
        <Text style={styles.addRowText}>{label}</Text>
      </Pressable>
    ) : null;
  const sectionHead = (title: string, count?: number) => (
    <Text style={styles.sectionTitle}>
      {title}
      {count !== undefined ? ` (${count})` : ''}
    </Text>
  );

  return (
    <View style={styles.root}>
      <ScrollView
        contentContainerStyle={styles.content}
        removeClippedSubviews
        keyboardShouldPersistTaps="handled"
        refreshControl={
          <RefreshControl refreshing={q.isRefetching} onRefresh={() => void q.refetch()} colors={[colors.brand]} tintColor={colors.brand} />
        }
      >
        {onBack ? (
          <Pressable onPress={onBack} accessibilityRole="button" accessibilityLabel={s('back')} hitSlop={6} style={styles.backBtn}>
            <Ionicons name="chevron-back" size={20} color={colors.brandDeep} />
            <Text style={styles.backText}>{s('back')}</Text>
          </Pressable>
        ) : null}
        <PageTitle title={s('onboarding.title')} sub={s('onboarding.sub')} />
        {!isOwner ? (
          <NoteLine icon="lock-closed-outline" text={s('staff_note')} />
        ) : null}
        {q.data && q.isError ? (
          <NoteLine icon="cloud-offline-outline" text={translateIn('english', 'audit.offline')} />
        ) : q.data && q.dataUpdatedAt && Date.now() - q.dataUpdatedAt > 180000 ? (
          <NoteLine icon="time-outline" text={translateIn('english', 'audit.stale')} />
        ) : null}
        {!q.data && q.isPending ? <LoadingCard /> : null}
        {!q.data && q.isError ? <ErrorCard onRetry={() => void q.refetch()} /> : null}

        {q.data ? (
          <>
            <View style={styles.progress} accessibilityLabel={s('step_of', { n: String(step) })}>
              {dots.map((label, i) => {
                const n = i + 1;
                const active = step === n;
                const done = step > n;
                return (
                  <Pressable
                    key={label}
                    disabled={n > step}
                    onPress={() => setStep(n)}
                    accessibilityRole="button"
                    accessibilityLabel={`${n}. ${label}`}
                    accessibilityState={{ selected: active, disabled: n > step }}
                    style={styles.dotWrap}
                  >
                    {active ? (
                      <Gradient colors={GRADIENTS.chip} style={styles.dotActive}>
                        <Text style={styles.dotNumActive}>{n}</Text>
                      </Gradient>
                    ) : (
                      <View style={[styles.dot, done && styles.dotDone]}>
                        {done ? (
                          <Ionicons name="checkmark" size={15} color="#15803D" />
                        ) : (
                          <Text style={styles.dotNum}>{n}</Text>
                        )}
                      </View>
                    )}
                    <Text style={[styles.dotLabel, active && styles.dotLabelActive]} numberOfLines={1}>{label}</Text>
                  </Pressable>
                );
              })}
            </View>
            {error ? (
              <Text style={styles.errorText} accessibilityLiveRegion="polite">{error}</Text>
            ) : null}

            {step === 1 ? (
              <FxSlide index={0}>
                <Text style={styles.stepTitle}>{s('onboarding.step1_title')}</Text>
                <View style={styles.typeGrid}>
                  {types.map((tp) => {
                    const active = bizType === tp.key;
                    return (
                      <Pressable
                        key={tp.key}
                        disabled={!isOwner}
                        onPress={() => setBizType(tp.key)}
                        accessibilityRole="button"
                        accessibilityLabel={tp.label}
                        accessibilityState={{ selected: active, disabled: !isOwner }}
                        style={({ pressed }) => [
                          styles.typeCard,
                          active && styles.typeCardActive,
                          pressed && styles.chipPressed,
                        ]}
                      >
                        {active ? (
                          <FxPop style={styles.typeCheck}>
                            <View style={styles.typeCheckCircle}>
                              <Ionicons name="checkmark" size={14} color="#fff" />
                            </View>
                          </FxPop>
                        ) : null}
                        <View style={styles.iconBox}>
                          <Ionicons name={tp.icon} size={22} color={colors.accentDeep} />
                        </View>
                        <Text style={styles.typeName}>{tp.label}</Text>
                        <Text style={styles.rowSub}>{tp.meta}</Text>
                      </Pressable>
                    );
                  })}
                </View>
                <View style={styles.card}>
                  <View style={styles.formBlock}>
                    <Text style={styles.rowTitle}>{s('settings.audience')}</Text>
                    <Text style={styles.rowSub}>{s('settings.audience_sub')}</Text>
                    <AudienceChips labels={{ mens: s('settings.audience_mens'), womens: s('settings.audience_womens'), both: s('settings.audience_both'), unset: s('settings.audience_unset') }} value={audience} disabled={!isOwner} onPick={(v) => setAudience(v)} />
                  </View>
                </View>
                {!bizType ? <Text style={styles.hint}>{s('onboarding.pick_type_hint')}</Text> : null}
                {primaryBtn(
                  'step1',
                  s('onboarding.next'),
                  () => {
                    if (!isOwner) {
                      setStep(2);
                      return;
                    }
                    void save('step1', { biz_type: bizType, audience, step: 1 }, () => setStep(2));
                  },
                  !bizType,
                )}
              </FxSlide>
            
              ) : null}

            {step === 2 ? (
              <FxSlide index={0}>
                <Text style={styles.stepTitle}>{s('onboarding.step2_title')}</Text>
                <View style={styles.card}>
                  <View style={styles.row}>
                    <View style={styles.iconBox}><Ionicons name="document-text-outline" size={20} color={colors.accentDeep} /></View>
                    <View style={styles.main}>
                      <Text style={styles.rowTitle}>{s('onboarding.step2_card_title')}</Text>
                      <Text style={styles.rowSub}>{s('onboarding.step2_card_sub')}</Text>
                    </View>
                  </View>
                  <View style={styles.formBlock}>
                    <Text style={styles.bodyText}>
                      {s('pdf_what_pre')}
                      <Text style={styles.bold}>{s('pdf_what_bold')}</Text>
                      {s('pdf_what_post')}
                    </Text>
                    {draftFile ? (
                      <Text style={styles.fileLine}>
                        {s('pdf_chosen')}: <Text style={styles.bold}>{draftFile}</Text>
                      </Text>
                    ) : null}
                  </View>
                </View>
                {ghostBtn(s('template_download'), () => {
                  void Linking.openURL(
                    `${API_BASE_URL}/dashboard/onboarding/template.pdf?type=${encodeURIComponent(bizType || 'salon')}`,
                  ).catch(() => setError(actionError(new Error('link'))));
                })}
                {isOwner
                  ? primaryBtn('pdf', draft ? s('pdf_choose_again') : s('onboarding.step2_choose_file'), () => void pickAndUploadPdf())
                  : null}
                {note(
                  <>
                    {s('pdf_note_pre')}
                    <Text style={styles.bold}>{s('pdf_note_bold')}</Text>
                    {s('pdf_note_post')}
                  </>,
                )}
                {foot(
                  1,
                  draft
                    ? primaryBtn('step2', s('onboarding.next'), () => setStep(3))
                    : primaryBtn('step2skip', s('onboarding.step3_skip'), () => setStep(4)),
                )}
              </FxSlide>
            ) : null}

            {step === 3 ? (
              <FxSlide index={0}>
                <Text style={styles.stepTitle}>{s('onboarding.step3_title')}</Text>
                {!draft ? (
                  <>
                    <Text style={styles.bodyText}>{s('draft_none')}</Text>
                    {foot(2, primaryBtn('step3skip', s('onboarding.step3_skip'), () => setStep(4)))}
                  </>
                ) : (
                  <>
                    <Text style={styles.bodyText}>
                      {s('draft_check_pre')}
                      <Text style={styles.bold}>{s('draft_check_bold')}</Text>
                      {s('draft_check_post')}
                    </Text>
                    {applied ? (
                      <View style={styles.successCard}>
                        <View style={styles.tickCircle}>
                          <Ionicons name="checkmark" size={18} color="#15803D" />
                        </View>
                        <Text style={styles.successCardText}>{s('draft_applied')}</Text>
                      </View>
                    ) : null}
                    {draft.warnings.length ? (
                      <View style={styles.warnBox}>
                        <Text style={styles.warnTitle}>{s('draft_warnings')}</Text>
                        {draft.warnings.map((w, i) => (
                          <View key={`${w}-${i}`} style={styles.warnRow}>
                            <Ionicons name="warning-outline" size={16} color="#B45309" />
                            <Text style={styles.warnText}>{w}</Text>
                          </View>
                        ))}
                      </View>
                    ) : null}

                    {(draft.removed_services ?? []).length ||
                    draft.profile_changes ||
                    draft.audience_change ? (
                      <View style={styles.warnBox}>
                        {(draft.removed_services ?? []).length ? (
                          <Text style={styles.warnText}>
                            {translateIn('english', 'audit.removed_services')}:{' '}
                            <Text style={styles.bold}>
                              {(draft.removed_services ?? [])
                                .map((r) => (typeof r === 'string' ? r : (r.name ?? '—')))
                                .join(', ')}
                            </Text>
                          </Text>
                        ) : null}
                        {Array.isArray(draft.profile_changes)
                          ? draft.profile_changes.map((c, i) => (
                              <Text key={`pc${i}`} style={styles.warnText}>
                                {translateIn('english', 'audit.profile_changes')}: {c.label}{' '}
                                {String(c.old ?? '—')} → {String(c.new ?? '—')}
                              </Text>
                            ))
                          : draft.profile_changes
                            ? Object.entries(draft.profile_changes).map(([k, v]) => (
                                <Text key={`pc-${k}`} style={styles.warnText}>
                                  {translateIn('english', 'audit.profile_changes')}: {k} → {String(v ?? '—')}
                                </Text>
                              ))
                            : null}
                        {draft.audience_change ? (
                          <Text style={styles.warnText}>
                            {translateIn('english', 'audit.audience_change')}:{' '}
                            {typeof draft.audience_change === 'string'
                              ? draft.audience_change
                              : `${String(draft.audience_change.old ?? '—')} → ${String(draft.audience_change.new ?? '—')}`}
                          </Text>
                        ) : null}
                      </View>
                    ) : null}

                    {sectionHead(s('sec_business'))}
                    <View style={styles.card}>
                      <View style={styles.formBlock}>
                        {field(s('f_name'), draft.business.name, (v) =>
                          patchDraft((d) => ({ ...d, business: { ...d.business, name: v } })),
                        )}
                        <View style={styles.editRow}>
                          {field(s('f_type'), draft.business.type, (v) =>
                            patchDraft((d) => ({ ...d, business: { ...d.business, type: v } })),
                            { flex: true },
                          )}
                          {field(s('f_phone'), draft.business.phone, (v) =>
                            patchDraft((d) => ({ ...d, business: { ...d.business, phone: v } })),
                            { flex: true },
                          )}
                        </View>
                        {field(s('f_address'), draft.business.address, (v) =>
                          patchDraft((d) => ({ ...d, business: { ...d.business, address: v } })),
                        )}
                        <Text style={styles.editLabel}>{s('settings.audience')}</Text>
                        <AudienceChips labels={{ mens: s('settings.audience_mens'), womens: s('settings.audience_womens'), both: s('settings.audience_both'), unset: s('settings.audience_unset') }} value={draft.business.audience} disabled={!isOwner} onPick={(v) => patchDraft((d) => ({ ...d, business: { ...d.business, audience: v } }))} />
                      </View>
                    </View>

                    {sectionHead(s('sec_services'), draft.services.length)}
                    <View style={styles.card}>
                      <View style={styles.formBlock}>
                        {draft.services.map((sv, i) => (
                          <View key={sv._uid ?? `svc-${i}`} style={styles.editBlock}>
                            <View style={styles.editRow}>
                              {field(s('f_service'), sv.name, (v) =>
                                patchDraft((d) => ({
                                  ...d,
                                  services: d.services.map((x, j) => (j === i ? { ...x, name: v } : x)),
                                })),
                                { flex: true },
                              )}
                              {deleteBtn(`${s('f_delete')} ${sv.name}`, () =>
                                patchDraft((d) => ({
                                  ...d,
                                  services: d.services.filter((_, j) => j !== i),
                                })),
                              )}
                            </View>
                            <View style={styles.editRow}>
                              {field(s('f_price'), Number.isFinite(sv.price) ? String(sv.price) : '', (v) =>
                                patchDraft((d) => ({
                                  ...d,
                                  services: d.services.map((x, j) =>
                                    j === i ? { ...x, price: Number(v) || 0 } : x,
                                  ),
                                })),
                                { numeric: true, flex: true },
                              )}
                              {field(s('f_duration'), String(sv.duration_min || ''), (v) =>
                                patchDraft((d) => ({
                                  ...d,
                                  services: d.services.map((x, j) =>
                                    j === i ? { ...x, duration_min: Number(v) || 0 } : x,
                                  ),
                                })),
                                { numeric: true, flex: true },
                              )}
                            </View>
                          </View>
                        ))}
                        {addBtn(s('add_service'), () =>
                          patchDraft((d) => ({
                            ...d,
                            services: [...d.services, { _uid: nextDraftUid(), name: '', price: NaN, duration_min: 0 }],
                          })),
                        )}
                      </View>
                    </View>

                    {sectionHead(s('sec_staff'), draft.staff.length)}
                    <View style={styles.card}>
                      <View style={styles.formBlock}>
                        {draft.staff.map((st, i) => (
                          <View key={st._uid ?? `staff-${i}`} style={styles.editBlock}>
                            <View style={styles.editRow}>
                              {field(s('f_name'), st.name, (v) =>
                                patchDraft((d) => ({
                                  ...d,
                                  staff: d.staff.map((x, j) => (j === i ? { ...x, name: v } : x)),
                                })),
                                { flex: true },
                              )}
                              {deleteBtn(`${s('f_delete')} ${st.name}`, () =>
                                patchDraft((d) => ({
                                  ...d,
                                  staff: d.staff.filter((_, j) => j !== i),
                                })),
                              )}
                            </View>
                            {field(s('f_staff_services'), st.services.join(', '), (v) =>
                              patchDraft((d) => ({
                                ...d,
                                staff: d.staff.map((x, j) =>
                                  j === i
                                    ? { ...x, services: v.split(',').map((y) => y.trim()).filter(Boolean) }
                                    : x,
                                ),
                              })),
                            )}
                            <View style={styles.editRow}>
                              <View style={styles.editFieldFlex}>
                                <DateTimeField
                                  mode="time"
                                  value={parseTimeHHMM(st.start)}
                                  onChange={(dt) =>
                                    patchDraft((d) => ({
                                      ...d,
                                      staff: d.staff.map((x, j) =>
                                        j === i ? { ...x, start: formatTimeHHMM(dt) } : x,
                                      ),
                                    }))
                                  }
                                  label={s('f_start')}
                                />
                              </View>
                              <View style={styles.editFieldFlex}>
                                <DateTimeField
                                  mode="time"
                                  value={parseTimeHHMM(st.end)}
                                  onChange={(dt) =>
                                    patchDraft((d) => ({
                                      ...d,
                                      staff: d.staff.map((x, j) =>
                                        j === i ? { ...x, end: formatTimeHHMM(dt) } : x,
                                      ),
                                    }))
                                  }
                                  label={s('f_end')}
                                />
                              </View>
                            </View>
                            <View style={styles.editRow}>
                              <View style={styles.editFieldFlex}>
                                <DateTimeField
                                  mode="time"
                                  value={st.break_start ? parseTimeHHMM(st.break_start) : null}
                                  onChange={(dt) =>
                                    patchDraft((d) => ({
                                      ...d,
                                      staff: d.staff.map((x, j) =>
                                        j === i ? { ...x, break_start: formatTimeHHMM(dt) } : x,
                                      ),
                                    }))
                                  }
                                  label={s('f_break_start')}
                                />
                              </View>
                              <View style={styles.editFieldFlex}>
                                <DateTimeField
                                  mode="time"
                                  value={st.break_end ? parseTimeHHMM(st.break_end) : null}
                                  onChange={(dt) =>
                                    patchDraft((d) => ({
                                      ...d,
                                      staff: d.staff.map((x, j) =>
                                        j === i ? { ...x, break_end: formatTimeHHMM(dt) } : x,
                                      ),
                                    }))
                                  }
                                  label={s('f_break_end')}
                                />
                              </View>
                            </View>
                            {field(
                              s('f_weekly_off'),
                              Array.isArray(st.weekly_off)
                                ? st.weekly_off.join(', ')
                                : (st.weekly_off ?? ''),
                              (v) =>
                                patchDraft((d) => ({
                                  ...d,
                                  staff: d.staff.map((x, j) =>
                                    j === i ? { ...x, weekly_off: v.trim() || null } : x,
                                  ),
                                })),
                            )}
                          </View>
                        ))}
                        {addBtn(s('add_staff'), () =>
                          patchDraft((d) => ({
                            ...d,
                            staff: [
                              ...d.staff,
                              {
                                _uid: nextDraftUid(),
                                name: '',
                                services: [],
                                start: '',
                                end: '',
                                break_start: null,
                                break_end: null,
                                weekly_off: null,
                              },
                            ],
                          })),
                        )}
                      </View>
                    </View>

                    {sectionHead(s('sec_hours'))}
                    <View style={styles.card}>
                      <View style={styles.formBlock}>
                        {DAYS.map(({ key, label }) => {
                          const range = draft.hours[key];
                          return (
                            <View key={key} style={styles.editBlock}>
                              <View style={styles.hoursHead}>
                                <Text style={styles.rowTitle}>{label}</Text>
                                {isOwner ? (
                                  <Pressable
                                    onPress={() =>
                                      patchDraft((d) => ({
                                        ...d,
                                        hours: {
                                          ...d.hours,
                                          [key]: range ? null : ['10:00', '19:00'],
                                        },
                                      }))
                                    }
                                    accessibilityRole="button"
                                    accessibilityLabel={`${label}: ${range ? s('f_closed') : s('f_open')}`}
                                    hitSlop={6}
                                    style={({ pressed }) => [pressed && styles.chipPressed]}
                                  >
                                    <View style={range ? styles.chip : styles.chipClosed}>
                                      <Text style={styles.chipText}>
                                        {range ? s('f_open') : s('f_closed')}
                                      </Text>
                                    </View>
                                  </Pressable>
                                ) : null}
                              </View>
                              {range ? (
                                <View style={styles.editRow}>
                                  <View style={styles.editFieldFlex}>
                                    <DateTimeField
                                      mode="time"
                                      value={parseTimeHHMM(range[0])}
                                      onChange={(dt) =>
                                        patchDraft((d) => ({
                                          ...d,
                                          hours: {
                                            ...d.hours,
                                            [key]: [formatTimeHHMM(dt), range[1]],
                                          },
                                        }))
                                      }
                                      label={s('f_open')}
                                    />
                                  </View>
                                  <View style={styles.editFieldFlex}>
                                    <DateTimeField
                                      mode="time"
                                      value={parseTimeHHMM(range[1])}
                                      onChange={(dt) =>
                                        patchDraft((d) => ({
                                          ...d,
                                          hours: {
                                            ...d.hours,
                                            [key]: [range[0], formatTimeHHMM(dt)],
                                          },
                                        }))
                                      }
                                      label={s('f_close')}
                                    />
                                  </View>
                                </View>
                              ) : null}
                            </View>
                          );
                        })}
                      </View>
                    </View>

                    {sectionHead(s('sec_holidays'), draft.closed_dates.length)}
                    <View style={styles.card}>
                      <View style={styles.formBlock}>
                        {draft.closed_dates.map((cd, i) => (
                          <View key={cd._uid ?? `hol-${i}`} style={styles.editBlock}>
                            <View style={styles.editRow}>
                              <View style={styles.editFieldFlex}>
                                <DateTimeField
                                  mode="date"
                                  value={parseISODate(cd.date)}
                                  onChange={(dt) =>
                                    patchDraft((d) => ({
                                      ...d,
                                      closed_dates: d.closed_dates.map((x, j) =>
                                        j === i ? { ...x, date: toISODate(dt) } : x,
                                      ),
                                    }))
                                  }
                                  label={s('f_date')}
                                />
                              </View>
                              {deleteBtn(`${s('f_delete')} ${cd.label}`, () =>
                                patchDraft((d) => ({
                                  ...d,
                                  closed_dates: d.closed_dates.filter((_, j) => j !== i),
                                })),
                              )}
                            </View>
                            {field(s('f_label'), cd.label, (v) =>
                              patchDraft((d) => ({
                                ...d,
                                closed_dates: d.closed_dates.map((x, j) =>
                                  j === i ? { ...x, label: v } : x,
                                ),
                              })),
                            )}
                          </View>
                        ))}
                        {addBtn(s('add_holiday'), () =>
                          patchDraft((d) => ({
                            ...d,
                            closed_dates: [...d.closed_dates, { _uid: nextDraftUid(), date: '', label: '' }],
                          })),
                        )}
                      </View>
                    </View>

                    {sectionHead(s('sec_faqs'), draft.faqs.length)}
                    <View style={styles.card}>
                      <View style={styles.formBlock}>
                        {draft.faqs.map((f, i) => (
                          <View key={f._uid ?? `faq-${i}`} style={styles.editBlock}>
                            <View style={styles.editRow}>
                              {field(s('f_question'), f.q, (v) =>
                                patchDraft((d) => ({
                                  ...d,
                                  faqs: d.faqs.map((x, j) => (j === i ? { ...x, q: v } : x)),
                                })),
                                { flex: true },
                              )}
                              {deleteBtn(`${s('f_delete')} ${f.q}`, () =>
                                patchDraft((d) => ({
                                  ...d,
                                  faqs: d.faqs.filter((_, j) => j !== i),
                                })),
                              )}
                            </View>
                            {field(s('f_answer'), f.a, (v) =>
                              patchDraft((d) => ({
                                ...d,
                                faqs: d.faqs.map((x, j) => (j === i ? { ...x, a: v } : x)),
                              })),
                              { multiline: true },
                            )}
                          </View>
                        ))}
                        {addBtn(s('add_faq'), () =>
                          patchDraft((d) => ({
                            ...d,
                            faqs: [...d.faqs, { _uid: nextDraftUid(), q: '', a: '' }],
                          })),
                        )}
                      </View>
                    </View>

                    {note(
                      <>
                        {s('draft_apply_note_pre')}
                        <Text style={styles.bold}>{s('draft_apply_note_bold')}</Text>
                        {s('draft_apply_note_post')}
                      </>,
                    )}
                    {foot(
                      2,
                      isOwner
                        ? primaryBtn('apply', s('draft_apply'), () => void applyDraft(), draft.can_confirm === false)
                        : primaryBtn('step3next', s('onboarding.next'), () => setStep(4)),
                    )}
                  </>
                )}
              </FxSlide>
            ) : null}

            {step === 4 ? (
              <FxSlide index={0}>
                <Text style={styles.stepTitle}>{s('onboarding.step4_title')}</Text>
                {waSaved && !waChange ? (
                  <>
                    <View style={waConnected || waLocal === 'saved' ? styles.successCard : styles.card}>
                      {waConnected ? (
                        <>
                          <View style={styles.tickCircle}>
                            <Ionicons name="checkmark" size={18} color="#15803D" />
                          </View>
                          <Text style={styles.successCardText}>{s('onboarding.step4_done')}</Text>
                        </>
                      ) : (
                        <View style={styles.formBlock}>
                          <View style={styles.pendingRow}>
                            <View style={styles.greenDot} />
                            <Text style={styles.rowTitle}>{s('wa_saved_title')}</Text>
                            <Badge kind="warm" label={s('onboarding.step4_pending_badge')} />
                          </View>
                          <Text style={styles.rowSub}>
                            {s('onboarding.step4_number_label')}:{' '}
                            <Text style={styles.bold}>{waMasked || '••••'}</Text>
                          </Text>
                          <Text style={styles.rowSub}>{s('onboarding.step4_pending_text')}</Text>
                          {waClaimCode ? (
                            <Text style={styles.rowSub}>
                              Proof code: <Text style={styles.bold}>{waClaimCode}</Text>
                              {waClaimMsg ? `\n${waClaimMsg}` : ''}
                            </Text>
                          ) : waClaimMsg ? (
                            <Text style={styles.rowSub}>{waClaimMsg}</Text>
                          ) : null}
                        </View>
                      )}
                    </View>
                    {isOwner ? (
                      <View style={styles.waBtnRow}>
                        <View style={styles.waBtnFlex}>
                          {ghostBtn(s('wa_change'), () => setWaChange(true))}
                        </View>
                        <View style={styles.waBtnFlex}>
                          <FxButton
                            variant="reject"
                            state={btnState.waRemove ?? 'idle'}
                            onPress={() => setConfirmRemoveWa(true)}
                            accessibilityLabel={s('wa_remove')}
                            outerStyle={styles.primaryOuter}
                            style={styles.removeBtn}
                            busyContent={<Text style={styles.removeText}>{translateIn('english', 'common.loading')}</Text>}
                          >
                            <Text style={styles.removeText}>{s('wa_remove')}</Text>
                          </FxButton>
                        </View>
                      </View>
                    ) : null}
                  </>
                ) : (
                  <View style={styles.card}>
                    <View style={styles.formBlock}>
                      <Text style={styles.rowTitle}>{s('wa_number_id')}</Text>
                      <Text style={styles.rowSub}>
                        {s('wa_guide_pre')}
                        <Text style={styles.bold}>{s('wa_guide_bold')}</Text>
                        {s('wa_guide_post')}
                      </Text>
                      <TextInput
                        value={waId}
                        onChangeText={(v) => setWaId(v.replace(/[^\d]/g, ''))}
                        editable={isOwner}
                        keyboardType="number-pad"
                        placeholder="123456789012345"
                        placeholderTextColor={colors.faint}
                        accessibilityLabel={s('wa_number_id')}
                        style={styles.editInput}
                      />
                    </View>
                  </View>
                )}
                {(!waSaved || waChange) && isOwner
                  ? primaryBtn('wa', s('onboarding.step4_connect'), () => void connectWhatsApp(), !waId.trim())
                  : null}
                {waChange ? ghostBtn(s('wa_keep'), () => setWaChange(false)) : null}
                {foot(
                  3,
                  primaryBtn('finish', s('onboarding.step4_open_dashboard'), () => {
                    if (!isOwner) {
                      onFinish?.();
                      return;
                    }
                    void save(
                      'finish',
                      { biz_type: bizType, audience, step: 4, finished: true },
                      () => onFinish?.(),
                    );
                  }),
                )}
                {checklist.length ? (
                  <View style={styles.card}>
                    <View style={styles.formBlock}>
                      <Text style={styles.rowTitle}>{s('onboarding.checklist_title')}</Text>
                    </View>
                    {checklist.map((item, i) => (
                      <View key={`${item.label}-${i}`} style={[styles.row, styles.rowBorderTop]}>
                        <View style={styles.main}>
                          <Text style={styles.rowTitle}>{item.label}</Text>
                          {item.note ? <Text style={styles.rowSub}>{item.note}</Text> : null}
                          {item.link && item.done === false && item.linkLabel ? (
                            <Pressable
                              onPress={() => {
                                const link = item.link.toLowerCase();
                                if (link.startsWith('http')) {
                                  void Linking.openURL(item.link).catch(() => undefined);
                                } else if (link.includes('whatsapp') || link.includes('connect')) {
                                  setStep(4);
                                } else if (link.includes('document') || link.includes('pdf') || link.includes('price') || link.includes('service')) {
                                  setStep(draft ? 3 : 2);
                                } else {
                                  setStep(1);
                                }
                              }}
                              accessibilityRole="button"
                              accessibilityLabel={item.linkLabel}
                              hitSlop={6}
                              style={styles.checkLinkBtn}
                            >
                              <Text style={styles.checkLink}>{item.linkLabel} ›</Text>
                            </Pressable>
                          ) : null}
                        </View>
                        <Badge
                          kind={item.done ? 'ok' : item.done === null ? 'cold' : 'warm'}
                          label={
                            item.done
                              ? s('onboarding.checklist_done')
                              : item.done === null
                                ? s('onboarding.checklist_note')
                                : s('onboarding.checklist_pending')
                          }
                        />
                      </View>
                    ))}
                  </View>
                ) : null}
              </FxSlide>
            ) : null}
          </>
        ) : null}
      </ScrollView>
      <ConfirmPopup
        visible={confirmRemoveWa}
        title={translateIn('english', 'hf.sure')}
        message={s('wa_remove_msg')}
        confirmLabel={translateIn('english', 'doc.yes_sure')}
        cancelLabel={translateIn('english', 'common.confirm_no')}
        danger
        busy={btnState.waRemove === 'busy'}
        onConfirm={() => void removeWhatsApp()}
        onCancel={() => setConfirmRemoveWa(false)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  content: { padding: 16, paddingBottom: 32, gap: 12, width: '100%', maxWidth: 560, alignSelf: 'center' },
  backBtn: { flexDirection: 'row', alignItems: 'center', gap: 2, minHeight: 44, alignSelf: 'flex-start' },
  backText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  progress: { flexDirection: 'row', backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line, borderRadius: radius.card, paddingVertical: 12, paddingHorizontal: 6 },
  dotWrap: { flex: 1, alignItems: 'center', gap: 5, minHeight: 52, justifyContent: 'center' },
  dot: { width: 32, height: 32, borderRadius: 16, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center' },
  dotDone: { backgroundColor: '#E7F6EC', borderColor: '#BBE7C8' },
  dotActive: { width: 32, height: 32, borderRadius: 16, alignItems: 'center', justifyContent: 'center', shadowColor: colors.brand, shadowOpacity: 0.25, shadowRadius: 6, shadowOffset: { width: 0, height: 3 }, elevation: 3 },
  dotNum: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.muted },
  dotNumActive: { fontFamily: fonts.bodyBold, fontSize: 14, color: '#fff' },
  dotLabel: { fontFamily: fonts.bodySemi, fontSize: 11.5, color: colors.muted },
  dotLabelActive: { color: colors.brandDeep, fontFamily: fonts.bodyBold },
  errorText: { fontFamily: fonts.bodySemi, fontSize: 13, lineHeight: 19, color: '#DC2626' },
  stepTitle: { fontFamily: fonts.headingSemi, fontSize: 20, color: colors.brandInk, marginBottom: 12 },
  typeGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10, marginBottom: 12 },
  typeCard: { width: '48%', flexGrow: 1, backgroundColor: colors.surface, borderWidth: 1.5, borderColor: colors.line, borderRadius: radius.card, padding: 14, gap: 5, minHeight: 118 },
  typeCardActive: { borderColor: colors.brand, backgroundColor: colors.surface2 },
  typeCheck: { position: 'absolute', top: 10, right: 10 },
  typeCheckCircle: { width: 24, height: 24, borderRadius: 12, backgroundColor: colors.brand, alignItems: 'center', justifyContent: 'center' },
  iconBox: { width: 40, height: 40, borderRadius: 11, backgroundColor: colors.surface2, alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  typeName: { fontFamily: fonts.bodyBold, fontSize: 15.5, color: colors.brandInk },
  card: { backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line, borderRadius: radius.card, overflow: 'hidden', paddingVertical: 4, marginBottom: 12 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 11, paddingHorizontal: 13, paddingVertical: 11, minHeight: 58 },
  rowBorderTop: { borderTopWidth: 1, borderTopColor: colors.line },
  main: { flex: 1, gap: 1 },
  rowTitle: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.ink2 },
  rowSub: { fontFamily: fonts.body, fontSize: 12.5, lineHeight: 18, color: '#45698C' },
  bodyText: { fontFamily: fonts.body, fontSize: 13.5, lineHeight: 20, color: '#45698C', marginBottom: 12 },
  formBlock: { paddingHorizontal: 13, paddingVertical: 11, gap: 8 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { borderWidth: 1, borderColor: colors.lineStrong, backgroundColor: '#fff', borderRadius: 12, minHeight: 44, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13 },
  chipActive: { borderWidth: 1, borderColor: 'transparent', borderRadius: 12, minHeight: 44, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13 }, // elevation nahi: Android chaukor shadow-box,
  chipPressed: { transform: [{ scale: 0.97 }] },
  chipText: { fontFamily: fonts.bodySemi, fontSize: 13.5, color: colors.ink2 },
  chipTextActive: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: '#fff' },
  obNote: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', backgroundColor: colors.surface2, borderWidth: 1, borderColor: colors.line, borderRadius: radius.card, padding: 12, marginBottom: 12 },
  obNoteText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C' },
  hint: { fontFamily: fonts.bodySemi, fontSize: 13, color: colors.muted, marginBottom: 10 },
  returnLine: { fontFamily: fonts.body, fontSize: 13, lineHeight: 19, color: '#45698C', marginBottom: 12 },
  price: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandInk },
  successCard: { flexDirection: 'row', gap: 11, alignItems: 'center', backgroundColor: '#E7F6EC', borderWidth: 1, borderColor: '#BBE7C8', borderRadius: radius.card, padding: 14, marginBottom: 12 },
  tickCircle: { width: 32, height: 32, borderRadius: 16, backgroundColor: '#DCFCE7', alignItems: 'center', justifyContent: 'center' },
  successCardText: { flex: 1, fontFamily: fonts.bodySemi, fontSize: 14, lineHeight: 20, color: '#14532D' },
  pendingRow: { flexDirection: 'row', gap: 9, alignItems: 'flex-start', marginTop: 4 },
  checkLink: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: colors.brand },
  checkLinkBtn: { minHeight: 44, justifyContent: 'center', alignSelf: 'flex-start', paddingVertical: 9, paddingHorizontal: 12 },
  foot: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 10 },
  backLink: { minHeight: 44, justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 12, minWidth: 84 },
  backLinkText: { fontFamily: fonts.bodyBold, fontSize: 14.5, color: colors.brandDeep },
  primaryOuter: { flex: 1, marginBottom: 10 },
  primaryBtn: { minHeight: 44, borderRadius: 13, alignItems: 'center', justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13, overflow: 'hidden' },
  ghostBtn: { minHeight: 44, borderRadius: 13, borderWidth: 1.5, borderColor: colors.lineStrong, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center', paddingVertical: 9, paddingHorizontal: 13 },
  ghostText: { fontFamily: fonts.bodyBold, fontSize: 15, color: colors.brandDeep },
  btnBg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  primaryText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#fff' },
  successText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#15803D' },
  bold: { fontFamily: fonts.bodyBold, color: colors.brandInk },
  fileLine: { fontFamily: fonts.body, fontSize: 13, color: '#45698C' },
  sectionTitle: {
    fontFamily: fonts.bodyBold,
    fontSize: 15,
    color: colors.brandInk,
    marginTop: 6,
    marginBottom: 8,
  },
  warnBox: {
    backgroundColor: '#FEF3D8',
    borderWidth: 1,
    borderColor: '#F5D9A8',
    borderRadius: radius.card,
    padding: 12,
    gap: 7,
    marginBottom: 12,
  },
  warnTitle: { fontFamily: fonts.bodyBold, fontSize: 13.5, color: '#92400E' },
  warnRow: { flexDirection: 'row', gap: 8, alignItems: 'flex-start' },
  warnText: { flex: 1, fontFamily: fonts.body, fontSize: 13, lineHeight: 18, color: '#92400E' },
  editBlock: {
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    padding: 11,
    gap: 9,
    backgroundColor: '#fff',
  },
  editRow: { flexDirection: 'row', gap: 8, alignItems: 'flex-end' },
  editField: { gap: 5 },
  editFieldFlex: { flex: 1, minWidth: 0 },
  editLabel: { fontFamily: fonts.bodyBold, fontSize: 12.5, color: colors.brandInk },
  editInput: {
    minHeight: 43,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 9,
    fontFamily: fonts.body,
    fontSize: 14.5,
    color: colors.ink2,
    backgroundColor: '#fff',
  },
  editInputMulti: { minHeight: 72, textAlignVertical: 'top' },
  deleteBtn: {
    width: 44,
    height: 44,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  addRowBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    minHeight: 42,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
    paddingVertical: 9,
    paddingHorizontal: 13,
  },
  addRowText: { fontFamily: fonts.bodyBold, fontSize: 14, color: colors.brandDeep },
  hoursHead: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 10,
  },
  chipClosed: {
    borderWidth: 1,
    borderColor: '#F3C2C2',
    backgroundColor: '#FDECEC',
    borderRadius: 12,
    minHeight: 44,
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 14,
  },
  greenDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: '#22C55E' },
  waBtnRow: { flexDirection: 'row', gap: 8 },
  waBtnFlex: { flex: 1 },
  removeBtn: {
    minHeight: 44,
    borderRadius: 13,
    borderWidth: 1.5,
    borderColor: '#F3C2C2',
    backgroundColor: '#fff',
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 9,
    paddingHorizontal: 13,
    overflow: 'hidden',
  },
  removeText: { fontFamily: fonts.bodyBold, fontSize: 15, color: '#DC2626' },
});
